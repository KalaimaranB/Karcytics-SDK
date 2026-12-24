"""Drives step advancement for an `AcademyManager` + `TutorialOverlay` pair.

`TutorialOverlay` only renders whatever step it's told to render — something
has to notice the step changed, find the widgets a step's
`target_widget_name(s)` refer to, wire up `InteractionStep`'s auto-advance
signal, and poll `VerificationStep`/`ForcedInteractionStep` validators on a
timer. In the Hub that's `WorkspaceWindow.timerEvent()`, deeply tied to
Hub-only concepts (`PluginStoreDialog`, `home_screen`, `FlowCanvas` guide
polygons). An isolated plugin's window has none of that — just one panel —
so this is a separate, smaller driver rather than an attempt to share the
Hub's own window-level logic: same step-type handling, scoped down to a
single `search_root` widget instead of switching between several pages.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRect, QTimer
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from .academy import AcademyManager
from .tutorial_highlight import TutorialHighlight
from .tutorial_models import (
    ActionStep,
    BranchingStep,
    ForcedInteractionStep,
    InteractionStep,
    IValidator,
    ValidationFailure,
    VerificationStep,
)
from .tutorial_overlay import TutorialOverlay

logger = logging.getLogger(__name__)

_VALIDATION_POLL_TICKS = 20
_TIMER_INTERVAL_MS = 100
_DEFAULT_FAILURE_HINT = "That doesn't look right — check the instructions above and try again."
# A VerificationStep with allow_interaction=True starts "failing" the instant
# it appears — the user hasn't acted yet, that's just its normal starting
# state. The safety-net banner below must not fire off the first ~2s poll
# tick (_VALIDATION_POLL_TICKS), or it flashes and disappears before anyone
# had a chance to read the step, let alone act on it. Give them real time.
_FAILURE_HINT_MIN_DELAY_MS = 15000


class AcademyStepDriver(QObject):
    """Polls `academy_manager.current_step` and drives `overlay` accordingly.

    `search_root` is where target widgets are looked up by object name
    (`findChild`/`findChildren`) — for an isolated plugin this is just its
    own panel. `state_provider` is called on demand to get whatever object a
    course's `IValidator`s expect to `validate()` against (e.g. a plugin's
    own `state`) — a no-op default returns `None` for courses that don't use
    `VerificationStep`/`ForcedInteractionStep` at all. `context_provider`
    likewise supplies the `context` passed to `IValidator.check()` (the
    panel's `academy_context()`).
    """

    def __init__(
        self,
        academy_manager: AcademyManager,
        overlay: TutorialOverlay,
        search_root: QWidget,
        *,
        state_provider: Callable[[], Any] | None = None,
        context_provider: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__()
        self._academy_manager = academy_manager
        self._overlay = overlay
        self._search_root = search_root
        self._state_provider = state_provider or (lambda: None)
        self._context_provider = context_provider or (lambda: None)

        self._connections: dict[str, Any] = {}
        self._last_step_id: str | None = None
        self._last_rendered_text: str | None = None
        self._verification_wait = 0
        self._verification_attempts = 0
        self._last_action_step_executed: str | None = None
        self._current_forced_step_id: str | None = None
        self._reported_subtask_errors: set[tuple[str, str]] = set()
        self._step_entered_at = 0.0
        self._stuck_hint_shown = False
        self._failure_hint_shown = False
        self._was_reviewing = False
        self._last_canvas_guide_active = False
        # In-window spotlights for targets in other windows (see _spotlight_rects).
        self._window_highlights: dict[QWidget, TutorialHighlight] = {}
        # Step whose targets were last scrolled into view (see _update_targets).
        self._revealed_step_id: str | None = None

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(_TIMER_INTERVAL_MS)

    def _tick(self) -> None:
        if not self._overlay.isVisible():
            return

        step = self._academy_manager.current_step
        if self._handle_no_active_step(step):
            return

        self._sync_overlay_geometry()
        if not step:
            return

        if self._handle_reviewing_state(step):
            return

        is_new_step = step.id != self._last_step_id
        if is_new_step:
            # Reset before _update_targets() below, not after — see that
            # call's own comment for why the ordering here matters.
            self._overlay._user_positioned = False

        # Resolved once per tick, before render_step() (if this is a step
        # change) rather than after: render_step() unconditionally ends
        # with its own _update_mask()/_reposition_cyto_and_bubble() call
        # using whatever self._overlay.target_rects currently holds — if
        # that still held the *previous* step's rects because this call
        # instead ran afterward, every single step transition produced a
        # real, visible one-tick flash: the spotlight/Cyto briefly wrong
        # (still the old step's target), immediately followed by the
        # correct one — the "half spotlighted scenes for half seconds" and
        # jump/freeze feeling reported from live use. This used to run
        # last in _tick() instead; moving it here (rather than calling it
        # twice — once early, once in its old spot) fixes the flash without
        # doubling the findChildren() work every transition already does.
        self._update_targets(step)

        if is_new_step:
            self._handle_step_changed(step)

        self._dispatch_step_updates(step)
        self._maybe_show_stuck_hint(step)

    def _handle_no_active_step(self, step: Any | None) -> bool:
        """Hides the overlay and clears the canvas guide if there's nothing to show.

        Returns True (and `_tick` should return early) only when there's
        neither a live step nor a completion screen on display.
        """
        has_completion = (
            getattr(self._overlay, "completion_container", None) is not None
            and self._overlay.completion_container.isVisible()
        )
        if step or has_completion:
            return False
        if self._last_step_id is not None:
            self._last_step_id = None
            self._apply_canvas_guide(None)
        self._overlay.hide()
        return True

    def _sync_overlay_geometry(self) -> None:
        new_geom = self._search_root.rect()
        if self._overlay.geometry() != new_geom:
            self._overlay.setGeometry(new_geom)
            self._overlay.raise_()

    def _handle_reviewing_state(self, step: Any) -> bool:
        """Returns True (and `_tick` should return early) while a past step is being reviewed.

        Read-only review of a past step is rendered by the overlay itself
        (see TutorialOverlay._render_review_step, triggered off
        ACADEMY_REVIEW_STATE_CHANGED) — this driver must not wire signals,
        poll validators, or touch targets/canvas guides for the *live* step
        while a past one is on screen, or an action taken elsewhere could
        silently advance/complete the real course out from under the review
        UI.
        """
        if self._academy_manager.is_reviewing:
            if not self._was_reviewing:
                self._apply_canvas_guide(None)
            self._was_reviewing = True
            return True

        if self._was_reviewing:
            # Returning from review: current_step never changed underneath
            # us (only the review pointer did), so _last_step_id is still
            # correct and the step-changed block below correctly does NOT
            # re-run — re-wiring here would create a duplicate Qt
            # connection alongside the one made before review started.
            # The overlay already re-rendered the live step itself (it
            # reacts to ACADEMY_REVIEW_STATE_CHANGED directly) — the only
            # thing exclusively this driver's job to restore is the
            # on-canvas guide, which was just cleared above while reviewing.
            self._was_reviewing = False
            self._apply_canvas_guide(step)
        return False

    def _handle_step_changed(self, step: Any) -> None:
        self._last_step_id = step.id
        self._last_rendered_text = step.text
        self._verification_wait = 0
        self._verification_attempts = 0
        self._last_action_step_executed = None
        self._step_entered_at = time.monotonic()
        self._stuck_hint_shown = False
        self._failure_hint_shown = False
        self._overlay.raise_()
        self._overlay.render_step(step)
        self._apply_canvas_guide(step)
        if isinstance(step, InteractionStep) and step.target_widget_name:
            self._wire_interaction_step(step)

    def _dispatch_step_updates(self, step: Any) -> None:
        if isinstance(step, VerificationStep) and step.validator:
            self._handle_verification_step(step)

        if isinstance(step, ForcedInteractionStep) and step.sub_tasks:
            self._process_forced_interaction_step(step)

        if isinstance(step, ActionStep) and step.id != self._last_action_step_executed:
            self._run_action_step(step)

    def _handle_verification_step(self, step: VerificationStep) -> None:
        # A validator can mutate its own step's .text in place (e.g. to
        # report live progress) — render_step() only ran in
        # _handle_step_changed() on an actual step change, so pick up
        # in-place text edits here too. Compares against the last *raw*
        # text this driver rendered, not `text_label.text()` — that getter
        # returns the already-rendered HTML `_update_text_rendering()`
        # produced (bold/italic/code markup converted, `<br>` inserted),
        # which never equals the raw markdown source once a step uses any
        # of that syntax. Comparing against it made this branch fire on
        # literally every tick, each time clobbering the correctly
        # rendered bubble with the raw, unconverted `**text**` straight
        # from `step.text`.
        if step.text != self._last_rendered_text:
            self._last_rendered_text = step.text
            self._overlay._update_text_rendering(step.text)
            # _update_text_rendering() only swaps the label's HTML — it
            # doesn't resize the bubble to fit it. render_step() (a real
            # step change) always follows its own text update with
            # _force_resize()/_update_mask(), but this in-place edit runs
            # instead of render_step(), so without the same follow-up here
            # the bubble stays sized for whatever shorter placeholder text
            # (e.g. "Scanning your run's real numbers...") it started with —
            # reported live as the real, dynamically-computed text (e.g.
            # naming the actual winning cluster ID) getting cut off mid
            # sentence once a validator rewrites its own step's text.
            self._overlay._force_resize()
            if not self._overlay._user_positioned:
                self._overlay._reposition_cyto_and_bubble(getattr(self._overlay, "target_rects", []))
            self._overlay._update_mask()
        self._verification_wait += 1
        if self._verification_wait > _VALIDATION_POLL_TICKS:
            self._verification_wait = 0
            self._poll_verification_step(step)

    def _maybe_show_stuck_hint(self, step: Any) -> None:
        """Surfaces `step.stuck_hint_text` once the user has been sitting on
        this step, with no advance, longer than `step.stuck_hint_after_ms`.

        Opt-in and purely informative — does not change routing, so it's
        safe to set on any step type (most usefully `InteractionStep`,
        where nothing else ever tells the user they clicked the wrong
        thing, or nothing at all).
        """
        after_ms = getattr(step, "stuck_hint_after_ms", None)
        if not after_ms or self._stuck_hint_shown:
            return
        elapsed_ms = (time.monotonic() - self._step_entered_at) * 1000
        if elapsed_ms < after_ms:
            return
        self._stuck_hint_shown = True
        hint = getattr(step, "stuck_hint_text", None) or step.text
        self._overlay.show_banner(hint, is_error=False, duration_ms=4000)

    def _apply_canvas_guide(self, step: Any | None) -> None:
        """Draws (or clears, on `step=None`) this step's dotted guide shape
        on the plugin's own canvas, if it has one.

        Mirrors the pre-isolation Hub's own `WorkspaceWindow.timerEvent()`,
        which walked the in-process `wizard_panel` for any child named
        "FlowCanvas" exposing `set_tutorial_guide()` — fully duck-typed, no
        plugin-specific import here, so any plugin's own canvas can opt in
        the same way flow-cytometry's `FlowCanvas` already does (see its
        `guide_data_poly`/`guide_rect`/`guide_range`/`guide_quadrant`
        step-metadata handling). That call was dropped when this driver
        replaced the Hub's window-level logic for isolated plugins (see
        this class's own docstring), which silently stopped every
        tutorial's on-canvas polygon/rect/range/quadrant guide from ever
        appearing again — no exception, the call to draw it just never
        happened.

        Skips the `findChildren`/`set_tutorial_guide` work entirely when
        this step has no guide to draw AND the previous step didn't leave
        one on screen to clear — `set_tutorial_guide()` always ends in a
        full canvas redraw (`draw_idle()`), and the vast majority of steps
        in any course never touch the canvas guide at all. Without this,
        every single step transition paid that redraw regardless of
        relevance — cheap early on when the canvas is empty, but a real,
        visible stall once real gated data/overlays make that redraw
        expensive (reported live: Course 2 feeling freezy between steps
        where Course 1's identical transitions didn't).
        """
        has_guide = self._step_has_canvas_guide(step)
        if not has_guide and not self._last_canvas_guide_active:
            return
        self._last_canvas_guide_active = has_guide

        for canvas in self._search_root.findChildren(QWidget, "FlowCanvas"):
            if hasattr(canvas, "set_tutorial_guide"):
                canvas.set_tutorial_guide(step)

    @staticmethod
    def _step_has_canvas_guide(step: Any | None) -> bool:
        if step is None:
            return False
        if getattr(step, "guide_poly", None):
            return True
        metadata = getattr(step, "metadata", None) or {}
        return any(metadata.get(key) for key in ("guide_data_poly", "guide_rect", "guide_range", "guide_quadrant"))

    def _wire_interaction_step(self, step: InteractionStep) -> None:
        # findChildren() only searches descendants, never search_root
        # itself — but for an isolated plugin, search_root IS "its own
        # panel" (see class docstring), and a step can legitimately target
        # that panel by name (e.g. course1/course2's gate steps wiring
        # "MainPanel" to catch the panel's own `gate_added_to_tree`
        # signal). Without this, such a step's target is unreachable no
        # matter what its objectName is set to.
        targets = self._search_root.findChildren(QWidget, step.target_widget_name)
        if self._search_root.objectName() == step.target_widget_name:
            targets = [self._search_root, *targets]
        for target_w in targets:
            if not hasattr(target_w, step.event_trigger):
                continue
            conn_key = f"{step.id}__{step.target_widget_name}__{step.event_trigger}__{id(target_w)}"
            if conn_key in self._connections:
                continue

            def _make_advancer(step_id: str) -> Callable[..., None]:
                def _advance(*_args: Any) -> None:
                    current = self._academy_manager.current_step
                    if current and current.id == step_id:
                        self._academy_manager.next_step()

                return _advance

            advancer = _make_advancer(step.id)
            self._connections[conn_key] = advancer
            try:
                getattr(target_w, step.event_trigger).connect(advancer)
            except Exception as e:
                logger.warning(f"Academy: failed to connect to {step.event_trigger}: {e}")

    def _poll_verification_step(self, step: VerificationStep) -> None:
        app_state, context = self._state_provider(), self._context_provider()
        try:  # a step without a validator never passes
            is_valid = step.validator is not None and step.validator.check(app_state, context)
        except Exception as e:
            logger.exception(f"Academy: VerificationStep validation error: {e}")
            is_valid = False

        if is_valid:
            self._verification_attempts = 0
            self._academy_manager.next_step(step.on_success_step_id)
            return

        failure = self._describe_validator_failure(step.validator, app_state, context)
        if failure is not None:
            self._overlay.show_banner(failure.reason)
            if failure.corrective:
                try:
                    failure.corrective(self._search_root)
                except Exception as e:
                    logger.exception(f"Academy: ValidationFailure corrective action error: {e}")
            if failure.retry_step_id:
                self._verification_attempts = 0
                self._academy_manager.next_step(failure.retry_step_id)
                return

        if not getattr(step, "allow_interaction", False) and step.on_fail_step_id:
            max_retries = getattr(step, "max_retries", 0)
            if self._verification_attempts >= max_retries:
                self._verification_attempts = 0
                self._academy_manager.next_step(step.on_fail_step_id)
            else:
                self._verification_attempts += 1
        elif not step.on_fail_step_id and failure is None and not self._failure_hint_shown:
            # Safety net: a VerificationStep with neither a richer
            # ValidationFailure nor a configured on_fail_step_id would
            # otherwise poll forever with unchanging step text — the
            # exact "the course just stalls" failure mode. At minimum,
            # tell the user something's wrong instead of staying silent.
            # Only once they've actually had time to act, though — see
            # _FAILURE_HINT_MIN_DELAY_MS above.
            elapsed_ms = (time.monotonic() - self._step_entered_at) * 1000
            min_delay = getattr(step, "stuck_hint_after_ms", None) or _FAILURE_HINT_MIN_DELAY_MS
            if elapsed_ms >= min_delay:
                self._failure_hint_shown = True
                self._overlay.show_banner(step.failure_hint or _DEFAULT_FAILURE_HINT, is_error=False)

    def _describe_validator_failure(
        self, validator: IValidator | None, app_state: Any, context: Any = None
    ) -> ValidationFailure | None:
        if validator is None:
            return None
        try:
            return validator.describe(app_state, context)
        except Exception as e:
            logger.exception(f"Academy: describe_failure error: {e}")
            return None

    def _process_forced_interaction_step(self, step: ForcedInteractionStep) -> None:
        if self._current_forced_step_id != step.id:
            self._current_forced_step_id = step.id
            self._reported_subtask_errors = set()

        self._verification_wait += 1
        if self._verification_wait <= _VALIDATION_POLL_TICKS:
            return
        self._verification_wait = 0

        app_state, context = self._state_provider(), self._context_provider()
        for task in step.sub_tasks:
            if self._academy_manager.active_subtask_progress.get(task.id, False):
                continue
            if not task.validator:
                self._academy_manager.complete_subtask(task.id)
                continue
            try:
                task_valid = task.validator.check(app_state, context)
            except Exception as e:
                if (step.id, task.id) not in self._reported_subtask_errors:
                    logger.exception(f"Academy: SubTask validation error for {task.id}: {e}")
                    self._reported_subtask_errors.add((step.id, task.id))
                task_valid = False
            if task_valid:
                self._academy_manager.complete_subtask(task.id)

        if getattr(step, "auto_advance_when_complete", False) and all(
            self._academy_manager.active_subtask_progress.get(task.id, False) for task in step.sub_tasks
        ):
            self._academy_manager.next_step(step.next_step_id)

    def _run_action_step(self, step: ActionStep) -> None:
        self._last_action_step_executed = step.id
        try:
            if step.action:
                step.action(self._search_root)
        except Exception as e:
            logger.exception(f"Academy: ActionStep error: {e}")
        self._academy_manager.next_step(step.next_step_id)

    def _update_targets(self, step: Any) -> None:
        targets: list[QWidget] = []
        names_list = getattr(step, "target_widget_names", [])

        if names_list:
            for name in names_list:
                by_name = [w for w in self._search_root.findChildren(QWidget, name) if w and w.isVisible()]
                if by_name:
                    targets.extend(by_name)
                else:
                    by_id = [
                        w
                        for w in self._search_root.findChildren(QWidget)
                        if w.property("tutorial_id") == name and w.isVisible()
                    ]
                    targets.extend(by_id or self._find_in_other_windows(name))
        else:
            name = getattr(step, "target_widget_name", "")
            if name:
                w = self._search_root.findChild(QWidget, name)
                if w and w.isVisible():
                    targets.append(w)

        # A step's first tick with targets: scroll them into view. Otherwise one
        # scrolled out of a sidebar is spotlit off-screen, Cyto and the bubble
        # follow it there, and the learner sees only the dim. Once per step,
        # so they can still scroll away afterwards. (Not before the targets
        # exist: a popup the step points into may open a few ticks later.)
        if targets and getattr(step, "id", None) != self._revealed_step_id:
            self._revealed_step_id = getattr(step, "id", None)
            _scroll_into_view(targets)

        rects = self._spotlight_rects(targets)
        rects.extend(self._collect_canvas_target_rects(step))
        self._overlay.set_targets(rects)

        scroll_target = None
        if targets and getattr(step, "allow_scroll", False):
            scroll_area = self._find_scroll_area_ancestor(targets[0])
            if scroll_area is not None:
                # QAbstractScrollArea's own scrolling logic lives on its
                # viewport, not the outer frame widget — sending a QWheelEvent
                # to the QScrollArea itself is silently a no-op (confirmed:
                # event() returns False, nothing scrolls); .viewport() is the
                # widget that actually needs it.
                scroll_target = scroll_area.viewport()
        self._overlay.set_scroll_target(scroll_target)

    def _spotlight_rects(self, targets: list[QWidget]) -> list[QRect]:
        """Overlay rects for `targets`; targets in other windows are framed there.

        A target in the overlay's own window gets a spotlight hole as usual.
        One inside another window — a dialog or popup, even one parented to
        the panel (so `findChildren()` finds it) — would otherwise be
        spotlit on the main window *underneath* that window. Those are framed
        inside their own window by a `TutorialHighlight` instead, and that
        window's frame becomes the overlay rect, so Cyto and the bubble steer
        clear of the whole window rather than sitting behind it.
        """
        import shiboken6

        # Forget windows that have since been destroyed (a closed dialog).
        self._window_highlights = {w: h for w, h in self._window_highlights.items() if shiboken6.isValid(w)}
        own_window = self._overlay.window()
        rects: list[QRect] = []
        elsewhere: dict[QWidget, list[QWidget]] = {}
        for w in targets:
            window = w.window()
            if window is None or window is own_window:
                # One hole for the target plus its companions (see
                # `_spotlight_companions`), not a hole each with the gap
                # between them left dimmed.
                rect = QRect()
                for part in [w, *_spotlight_companions(w)]:
                    local_pos = self._overlay.mapFromGlobal(part.mapToGlobal(part.rect().topLeft()))
                    rect = rect.united(QRect(local_pos, part.size()))
                rects.append(rect)
            else:
                inner = elsewhere.setdefault(window, [])
                if w is not window and w not in inner:
                    inner.append(w)

        for window, widgets in elsewhere.items():
            highlight = self._window_highlights.get(window)
            if highlight is None:
                highlight = TutorialHighlight(window)
                self._window_highlights[window] = highlight
            highlight.show_on(widgets)
            frame = window.frameGeometry()
            rects.append(QRect(self._overlay.mapFromGlobal(frame.topLeft()), frame.size()))
        for window, highlight in self._window_highlights.items():
            if window not in elsewhere:
                highlight.clear()
        return rects

    def _find_in_other_windows(self, name: str) -> list[QWidget]:
        """Visible widgets named `name` in this process's *other* top-level
        windows — e.g. the SDK Preferences dialog, a separate window parented
        to the plugin's main window rather than living under `search_root`.

        The overlay can't paint over another window, so such a target isn't
        really spotlit — but mapping its rect in (via global coords, like any
        other target) moves Cyto and the bubble out from behind it instead
        of leaving them centred underneath where they can't be read. The
        whole containing window is returned after the named widget(s) for
        that reason: positioning only steers clear of target rects, so with
        just (say) a nav list inside the dialog, Cyto would land right next
        to it — still on top of the rest of the dialog.
        """
        own_window = self._search_root.window()
        found: list[QWidget] = []
        for top in QApplication.topLevelWidgets():
            if top is own_window or not top.isVisible():
                continue
            matches = [w for w in top.findChildren(QWidget, name) if w.isVisible()]
            if top.objectName() == name or matches:
                found.extend([*matches, top])
        return found

    def _collect_canvas_target_rects(self, step: Any) -> list[QRect]:
        """Duck-typed extension point, mirroring _apply_canvas_guide()'s
        FlowCanvas hook: a descendant that draws its own sub-elements inside
        a QGraphicsScene/canvas (so they're never QWidgets findChildren()
        could ever see, e.g. individual Pipeline nodes) can expose
        get_tutorial_target_rects(step) -> list[QRect] (global coords) to
        contribute additional tight spotlight rects computed from its own
        internal geometry. Gated on step.metadata so the extra
        findChildren(QWidget) scan only runs for the handful of steps that
        actually use it.
        """
        if not getattr(step, "metadata", None):
            return []
        rects: list[QRect] = []
        for w in self._search_root.findChildren(QWidget):
            get_rects = getattr(w, "get_tutorial_target_rects", None)
            if get_rects is None:
                continue
            for r in get_rects(step):
                rects.append(QRect(self._overlay.mapFromGlobal(r.topLeft()), r.size()))
        return rects

    @staticmethod
    def _find_scroll_area_ancestor(widget: QWidget) -> QScrollArea | None:
        """Walks up from `widget` to the nearest enclosing `QScrollArea`, so
        `allow_scroll=True` can forward wheel events there even when the
        step's own target has scrolled outside its viewport — see
        `TutorialOverlay.wheelEvent()`.
        """
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                return parent
            parent = parent.parentWidget()
        return None


def _spotlight_companions(widget: QWidget) -> list[QWidget]:
    """Visible widgets spotlit together with `widget` as one component.

    A target opts in with a `tutorial_spotlight_with` dynamic property — the
    object name (or a list of them) of widgets that read as part of it, e.g.
    the "X:" label in front of an axis dropdown. Each name resolves to the
    nearest match walking up from `widget`, so several copies of the same
    panel (one per open plot) each pair with their own label.
    """
    names = widget.property("tutorial_spotlight_with")
    if isinstance(names, str):
        names = [names]
    companions: list[QWidget] = []
    for name in names or []:
        ancestor = widget.parentWidget()
        while ancestor is not None:
            found = [c for c in ancestor.findChildren(QWidget, name) if c.isVisible()]
            if found or ancestor.isWindow():
                companions.extend(found)
                break
            ancestor = ancestor.parentWidget()
    return companions


def _scroll_into_view(widgets: list[QWidget]) -> None:
    """Scrolls each widget's nearest `QScrollArea` so it shows — last
    first, so when they don't all fit, the first-named one wins.
    """
    for w in reversed(widgets):
        area = AcademyStepDriver._find_scroll_area_ancestor(w)
        if area is not None:
            area.ensureWidgetVisible(w, 0, 0)


# ── Generic Academy launch — shared by any isolated plugin's own UI trigger ──
#
# Originally private to `ui_daemon_runtime.py`'s Help-menu wiring. Promoted
# here, public, so a plugin can drive its own additional entry points (a
# toolbar button via `components.AcademyButton`, a ribbon action, ...)
# through the exact same path instead of each plugin re-implementing it.
# `ui_daemon_runtime.py`'s Help > Academy action now calls straight through
# to `open_academy()` below.


def _academy_context(panel: QWidget) -> Any:
    """The panel's `academy_context()`, for a panel that is a PluginBase (others have none)."""
    provider = getattr(panel, "academy_context", None)
    return provider() if callable(provider) else None


def academy_next_step(academy_manager: AcademyManager, panel: QWidget) -> None:
    """Handles the Academy overlay's "Next →" button for any isolated plugin.

    Mirrors the Hub's own (pre-isolation) `WorkspaceWindow._on_tutorial_next()`:
    a `BranchingStep` picks its first option as the target (or completes the
    course on the `"__complete__"` sentinel); an interactive
    `VerificationStep`'s "Check ✓" button runs its validator immediately
    instead of waiting for `AcademyStepDriver`'s own poll tick; anything else
    just advances along `next_step_id`.
    """
    step = academy_manager.current_step
    if step and isinstance(step, BranchingStep):
        first_target = next(iter(step.options.values()), None)
        if first_target == "__complete__":
            academy_manager.complete_course()
            academy_manager.current_step = None
            academy_manager._emit_step_changed()
        elif first_target:
            academy_manager.next_step(first_target)
        return

    if step and isinstance(step, VerificationStep) and step.allow_interaction:
        app_state = getattr(panel, "state", None)
        if step.validator and step.validator.check(app_state, _academy_context(panel)):
            academy_manager.next_step(step.on_success_step_id)
        elif step.on_fail_step_id:
            academy_manager.next_step(step.on_fail_step_id)
        return

    academy_manager.next_step()


def build_academy_overlay(window: QWidget, panel: QWidget) -> TutorialOverlay:
    """Builds (once) the `TutorialOverlay` + `AcademyStepDriver` pair for a
    plugin's own Academy entry point, caching both on `window` so repeat
    callers (e.g. clicking a toolbar button twice) reuse the same overlay
    instead of stacking duplicates.
    """
    from .runtime_services import academy_event_bus, tutorial_manager

    overlay = TutorialOverlay(tutorial_manager, academy_event_bus, panel)

    def _on_skip() -> None:
        tutorial_manager.active_course = None
        tutorial_manager.current_step = None
        overlay.hide()

    def _on_next_clicked() -> None:
        # While reviewing, "Next" pages forward through already-visited
        # history instead of advancing the live course — see
        # AcademyManager.review_next(). It's a no-op past the live step.
        if tutorial_manager.is_reviewing:
            tutorial_manager.review_next()
        else:
            academy_next_step(tutorial_manager, panel)

    overlay.btn_next.clicked.connect(_on_next_clicked)
    overlay.skip_requested.connect(_on_skip)
    # A plugin that saves courses in its workflows (see AcademyLockCard)
    # handles ⏸ Pause itself; it turns the button on with set_pausable().
    on_pause = getattr(panel, "on_academy_pause_requested", None)
    if callable(on_pause):
        overlay.pause_requested.connect(on_pause)
    window._academy_overlay = overlay  # type: ignore[attr-defined]  # kept on the window so it lives as long as the window
    window._academy_driver = AcademyStepDriver(  # type: ignore[attr-defined]  # kept on the window so it lives as long as the window
        tutorial_manager,
        overlay,
        panel,
        state_provider=lambda: getattr(panel, "state", None),
        context_provider=lambda: _academy_context(panel),
    )
    return overlay


def show_academy_overlay(window: QWidget, panel: QWidget) -> TutorialOverlay:
    """Shows this plugin's Academy overlay over `panel`, building it on first use."""
    overlay = getattr(window, "_academy_overlay", None) or build_academy_overlay(window, panel)
    overlay.setGeometry(panel.rect())
    overlay.show()
    overlay.raise_()
    return overlay


def open_academy(window: QWidget, panel: QWidget) -> None:
    """Opens this plugin's Academy course catalogue for `panel`.

    The single shared entry point for triggering this plugin's own
    `AcademyManager` UI — used by an isolated window's Help > Academy menu
    action and by any in-panel trigger a plugin adds itself (e.g.
    `components.AcademyButton` dropped into a toolbar). Shows
    `AcademyCatalogWindow` — the same course-picker (cards, progress,
    badges) the pre-isolation Hub showed — rather than silently jumping
    into a course; picking one there starts it and raises the
    `TutorialOverlay`. `window` just needs to tolerate two extra attributes
    being stashed on it (`_academy_overlay`, `_academy_driver`) — a
    `QMainWindow` in practice, but nothing here requires it.
    """
    from .academy_window import AcademyCatalogWindow
    from .dialogs import show_info
    from .runtime_services import tutorial_manager

    plugin_id = os.environ.get("KARCYTICS_PLUGIN_ID", "unknown")
    courses = tutorial_manager.get_courses_for_module(plugin_id)
    if not courses:
        show_info(window, "Karcytics Academy", "No courses are available for this module yet.")
        return

    def _start(course_id: str) -> None:
        # A panel that runs courses inside its own workflows starts them
        # itself (e.g. turning the workflow into an Academy workflow first).
        starter = getattr(panel, "start_academy_course", None)
        if callable(starter):
            starter(course_id)
            return
        tutorial_manager.start_course_confirmed(course_id)
        show_academy_overlay(window, panel)

    def _resume(course_id: str, attempt: dict[str, Any]) -> None:
        resumer = getattr(panel, "resume_academy_course", None)
        if callable(resumer):
            resumer(course_id, attempt)
        else:
            _start(course_id)

    dialog = AcademyCatalogWindow(tutorial_manager, plugin_id, _start, parent=window, on_resume_course=_resume)
    dialog.exec()
    # The catalogue's "Show Cyto character" checkbox may have been flipped
    # with a course already on screen.
    overlay = getattr(window, "_academy_overlay", None)
    if overlay is not None:
        overlay.refresh_character()

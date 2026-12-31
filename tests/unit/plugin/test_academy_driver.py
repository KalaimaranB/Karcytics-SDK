"""Unit tests for karcytics_sdk.plugin.academy_driver.AcademyStepDriver's
mistake-handling: `IValidator.describe_failure()` routing/corrective actions,
and the "no on_fail_step_id configured" safety-net banner.

Calls the driver's polling/hint methods directly rather than driving it
through its QTimer — the timer cadence isn't what's under test here, the
failure-handling logic is.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QSlider, QVBoxLayout, QWidget

from karcytics_sdk.plugin.academy import AcademyManager
from karcytics_sdk.plugin.academy_driver import AcademyStepDriver
from karcytics_sdk.plugin.tutorial_models import (
    Course,
    InfoStep,
    InteractionStep,
    IValidator,
    ValidationFailure,
    VerificationStep,
)
from karcytics_sdk.plugin.tutorial_overlay import TutorialOverlay


class SucceedingValidator(IValidator):
    def validate(self, app_state: Any) -> bool:
        return True


class FakeEventBus:
    def __init__(self) -> None:
        self.subscriptions: dict[str, list[Any]] = {}

    def subscribe(self, topic: str, callback: Any) -> None:
        self.subscriptions.setdefault(topic, []).append(callback)

    def unsubscribe(self, topic: str, callback: Any) -> None:
        if topic in self.subscriptions and callback in self.subscriptions[topic]:
            self.subscriptions[topic].remove(callback)

    def emit(self, topic: str, *args: Any) -> None:
        for callback in list(self.subscriptions.get(topic, [])):
            callback(*args)


class CorrectiveValidator(IValidator):
    """Always fails; reports a fix the driver should apply and a step to
    retry, mirroring GateShapeValidator's misnamed-gate auto-rename path.
    """

    def __init__(self) -> None:
        self.corrective_calls: list[Any] = []

    def validate(self, app_state: Any) -> bool:
        return False

    def describe_failure(self, app_state: Any) -> ValidationFailure | None:
        return ValidationFailure(
            reason="Right shape, wrong name — fixing it for you.",
            corrective=self.corrective_calls.append,
            retry_step_id="fixed_info",
        )


class SilentlyFailingValidator(IValidator):
    """Always fails and offers no diagnosis — the case a course author
    forgot to give an on_fail_step_id for.
    """

    def validate(self, app_state: Any) -> bool:
        return False


def make_driver(course: Course, bus: FakeEventBus, tmp_path) -> tuple[AcademyStepDriver, AcademyManager, list[tuple]]:
    manager = AcademyManager(event_bus=bus, persistence_dir=tmp_path / "academy")
    manager.register_storyboard("m", course)
    manager.start_course_confirmed(course.id)

    root = QWidget()
    overlay = TutorialOverlay(manager, bus, parent=root)
    banners: list[tuple] = []
    overlay.show_banner = lambda text, **kw: banners.append((text, kw))  # type: ignore[method-assign]

    driver = AcademyStepDriver(manager, overlay, root, state_provider=lambda: root)
    return driver, manager, banners


@pytest.fixture
def bus() -> FakeEventBus:
    return FakeEventBus()


class TestDescribeFailureRouting:
    def test_corrective_action_runs_and_routes_to_retry_step(self, bus, tmp_path):
        validator = CorrectiveValidator()
        course = Course(
            id="c1",
            title="T",
            steps=[
                VerificationStep(id="check", text="Checking...", validator=validator, on_success_step_id="done"),
                InfoStep(id="fixed_info", text="Fixed it for you."),
                InfoStep(id="done", text="Done"),
            ],
        )
        driver, manager, banners = make_driver(course, bus, tmp_path)

        driver._poll_verification_step(manager.current_step)

        assert validator.corrective_calls, "corrective() must be invoked on failure"
        assert manager.current_step.id == "fixed_info"
        assert banners and "Right shape, wrong name" in banners[0][0]

    def test_no_describe_failure_and_no_on_fail_step_id_shows_safety_net_banner(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                VerificationStep(
                    id="check",
                    text="Checking...",
                    validator=SilentlyFailingValidator(),
                    on_success_step_id="done",
                ),
                InfoStep(id="done", text="Done"),
            ],
        )
        driver, manager, banners = make_driver(course, bus, tmp_path)
        step_before = manager.current_step

        # Fresh step: the user hasn't had a chance to act yet, so a "wrong"
        # verdict on the very first poll must NOT flash a banner.
        driver._step_entered_at = time.monotonic()
        driver._poll_verification_step(manager.current_step)
        assert not banners, "no banner until the user has had real time to act"
        assert manager.current_step is step_before

        # Once they've plausibly had a chance to act (and still fail): show it.
        driver._step_entered_at = time.monotonic() - 999.0
        driver._poll_verification_step(manager.current_step)
        assert banners, "a step with no failure diagnosis and no on_fail_step_id must still surface a hint"
        assert manager.current_step is step_before

        # Only shown once per step visit, not spammed every poll tick.
        driver._poll_verification_step(manager.current_step)
        assert len(banners) == 1

    def test_failure_hint_field_overrides_default_safety_net_text(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                VerificationStep(
                    id="check",
                    text="Checking...",
                    validator=SilentlyFailingValidator(),
                    on_success_step_id="done",
                    failure_hint="Try double-clicking the sample first.",
                ),
                InfoStep(id="done", text="Done"),
            ],
        )
        driver, manager, banners = make_driver(course, bus, tmp_path)
        driver._step_entered_at = time.monotonic() - 999.0

        driver._poll_verification_step(manager.current_step)

        assert banners[0][0] == "Try double-clicking the sample first."

    def test_stuck_hint_after_ms_overrides_the_default_safety_net_delay(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                VerificationStep(
                    id="check",
                    text="Checking...",
                    validator=SilentlyFailingValidator(),
                    on_success_step_id="done",
                    stuck_hint_after_ms=1,
                ),
                InfoStep(id="done", text="Done"),
            ],
        )
        driver, manager, banners = make_driver(course, bus, tmp_path)
        driver._step_entered_at = time.monotonic() - 1.0  # well past the 1ms override

        driver._poll_verification_step(manager.current_step)

        assert banners, "a per-step stuck_hint_after_ms should shorten the default 15s safety-net delay"

    def test_on_fail_step_id_still_wins_when_no_describe_failure_result(self, bus, tmp_path):
        """Existing behavior (retry loop / max_retries routing) must be
        unaffected when a validator has no describe_failure override.
        """
        course = Course(
            id="c1",
            title="T",
            steps=[
                VerificationStep(
                    id="check",
                    text="Checking...",
                    validator=SilentlyFailingValidator(),
                    on_success_step_id="done",
                    on_fail_step_id="fail_step",
                    max_retries=0,
                ),
                InfoStep(id="fail_step", text="Try again"),
                InfoStep(id="done", text="Done"),
            ],
        )
        driver, manager, banners = make_driver(course, bus, tmp_path)

        driver._poll_verification_step(manager.current_step)

        assert manager.current_step.id == "fail_step"
        assert not banners, "the pre-existing on_fail_step_id path shouldn't gain a new banner"


class TestStuckHint:
    def test_shows_hint_once_after_configured_idle_time_elapses(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(
                    id="s1",
                    text="Click the thing",
                    stuck_hint_text="Still there? Click the highlighted button.",
                    stuck_hint_after_ms=1,
                ),
            ],
        )
        driver, manager, banners = make_driver(course, bus, tmp_path)
        driver._step_entered_at = time.monotonic() - 1.0  # well past 1ms threshold

        driver._maybe_show_stuck_hint(manager.current_step)
        driver._maybe_show_stuck_hint(manager.current_step)  # should not repeat

        assert banners == [("Still there? Click the highlighted button.", {"is_error": False, "duration_ms": 4000})]

    def test_no_stuck_hint_after_ms_configured_is_a_noop(self, bus, tmp_path):
        course = Course(id="c1", title="T", steps=[InfoStep(id="s1", text="Hi")])
        driver, manager, banners = make_driver(course, bus, tmp_path)
        driver._step_entered_at = time.monotonic() - 999.0

        driver._maybe_show_stuck_hint(manager.current_step)

        assert banners == []


class SelfSignalWidget(QWidget):
    """Mirrors FlowCytometryPanel: a search_root that is ALSO the widget
    an InteractionStep wants to listen on (e.g. its own gate_added_to_tree),
    not just a container searched for some descendant target.
    """

    triggered = Signal()


class TestWireInteractionStepSelfTarget:
    def test_search_root_can_be_its_own_wiring_target(self, bus, tmp_path):
        """findChildren() only returns descendants, never search_root
        itself — so a step whose target_widget_name names search_root's
        own objectName (as course1/course2's gate steps do with
        "MainPanel") must still get wired, or its auto-advance signal is
        unreachable no matter what the objectName is set to.
        """
        course = Course(
            id="c1",
            title="T",
            steps=[
                InteractionStep(
                    id="draw",
                    text="Draw it",
                    target_widget_name="MainPanel",
                    event_trigger="triggered",
                    next_step_id="done",
                ),
                InfoStep(id="done", text="Done"),
            ],
        )
        manager = AcademyManager(event_bus=bus, persistence_dir=tmp_path / "academy")
        manager.register_storyboard("m", course)
        manager.start_course_confirmed(course.id)

        root = SelfSignalWidget()
        root.setObjectName("MainPanel")
        overlay = TutorialOverlay(manager, bus, parent=root)
        driver = AcademyStepDriver(manager, overlay, root, state_provider=lambda: root)

        driver._wire_interaction_step(manager.current_step)
        root.triggered.emit()

        assert manager.current_step.id == "done"


class FakeCanvas(QWidget):
    """Stands in for flow-cytometry's own FlowCanvas — records every
    set_tutorial_guide() call so a test can assert exactly when the guide
    is cleared/restored around a review-mode round trip.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FlowCanvas")
        self.guide_calls: list[Any] = []

    def set_tutorial_guide(self, step: Any) -> None:
        self.guide_calls.append(step)


def make_visible_driver(
    course: Course, bus: FakeEventBus, tmp_path, root: QWidget | None = None
) -> tuple[AcademyStepDriver, AcademyManager, QWidget, TutorialOverlay]:
    """Like make_driver(), but the overlay reports itself as visible so
    _tick() actually runs its body instead of early-returning — needed to
    exercise _tick()'s review-mode short-circuit rather than calling the
    driver's per-step-type methods directly.
    """
    manager = AcademyManager(event_bus=bus, persistence_dir=tmp_path / "academy")
    manager.register_storyboard("m", course)
    manager.start_course_confirmed(course.id)

    root = root if root is not None else QWidget()
    overlay = TutorialOverlay(manager, bus, parent=root)
    overlay.isVisible = lambda: True  # type: ignore[method-assign]

    driver = AcademyStepDriver(manager, overlay, root, state_provider=lambda: root)
    return driver, manager, root, overlay


class TestReviewModeShortCircuit:
    def test_tick_skips_verification_polling_while_reviewing(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(id="step_1", text="First", next_step_id="step_2"),
                VerificationStep(
                    id="step_2",
                    text="Checking...",
                    validator=SucceedingValidator(),
                    on_success_step_id="step_3",
                ),
                InfoStep(id="step_3", text="Third"),
            ],
        )
        driver, manager, _root, _overlay = make_visible_driver(course, bus, tmp_path)
        manager.next_step()  # -> step_2 (live, VerificationStep)
        manager.review_previous()  # reviewing step_1

        for _ in range(30):  # well past _VALIDATION_POLL_TICKS
            driver._tick()

        assert manager.current_step.id == "step_2", "a passing validator must not advance the live course"
        assert driver._verification_wait == 0, "the verification poll counter must never move while reviewing"

    def test_tick_skips_interaction_wiring_while_reviewing(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(id="step_1", text="First", next_step_id="step_2"),
                InteractionStep(
                    id="step_2",
                    text="Click it",
                    target_widget_name="MainPanel",
                    event_trigger="triggered",
                    next_step_id="step_3",
                ),
                InfoStep(id="step_3", text="Third"),
            ],
        )
        root = SelfSignalWidget()
        root.setObjectName("MainPanel")
        driver, manager, _root, _overlay = make_visible_driver(course, bus, tmp_path, root=root)
        manager.next_step()  # -> step_2 (live, InteractionStep)
        manager.review_previous()  # reviewing step_1

        driver._tick()

        assert driver._connections == {}, "reviewing must never wire the live step's interaction signal"

    def test_return_to_current_restores_canvas_guide_without_duplicate_wiring(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(id="step_1", text="First", next_step_id="step_2"),
                InteractionStep(
                    id="step_2",
                    text="Click it",
                    target_widget_name="MainPanel",
                    event_trigger="triggered",
                    next_step_id="step_3",
                    # _apply_canvas_guide() now skips the whole
                    # findChildren/set_tutorial_guide call for a step with
                    # no guide to draw (and none previously active) — this
                    # step needs real guide metadata for the review round
                    # trip below to actually exercise clear-on-review/
                    # restore-on-return rather than being skipped entirely.
                    metadata={"guide_rect": (0.0, 1.0, 0.0, 1.0)},
                ),
                InfoStep(id="step_3", text="Third"),
            ],
        )
        root = SelfSignalWidget()
        root.setObjectName("MainPanel")
        canvas = FakeCanvas(root)
        driver, manager, _root, _overlay = make_visible_driver(course, bus, tmp_path, root=root)

        manager.next_step()  # -> step_2 (live, InteractionStep)
        driver._tick()  # wires step_2 + applies its canvas guide
        assert len(driver._connections) == 1
        assert canvas.guide_calls[-1] is manager.current_step

        manager.review_previous()  # reviewing step_1
        driver._tick()  # must clear the canvas guide, not touch wiring
        assert canvas.guide_calls[-1] is None
        assert len(driver._connections) == 1, "review must not tear down the existing connection either"

        manager.return_to_current()
        driver._tick()  # must restore the guide, without re-wiring the signal


class TestCanvasGuideSkipping:
    """`_apply_canvas_guide()` must skip the findChildren/set_tutorial_guide
    work entirely for a step with no guide to draw and none previously on
    screen — `set_tutorial_guide()` always ends in a full canvas redraw, and
    calling it on every single transition regardless of relevance is what
    made later courses (real gated data on screen) feel freezy compared to
    early ones (near-empty canvas), even though the transition logic itself
    was identical.
    """

    def test_guide_less_steps_never_touch_the_canvas(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(id="step_1", text="First", next_step_id="step_2"),
                InfoStep(id="step_2", text="Second", next_step_id="step_3"),
                InfoStep(id="step_3", text="Third"),
            ],
        )
        root = QWidget()
        canvas = FakeCanvas(root)
        driver, manager, _root, _overlay = make_visible_driver(course, bus, tmp_path, root=root)

        driver._tick()  # step_1
        manager.next_step()
        driver._tick()  # step_2
        manager.next_step()
        driver._tick()  # step_3

        assert canvas.guide_calls == []

    def test_a_guide_bearing_step_still_draws_it(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(id="step_1", text="First", next_step_id="step_2"),
                InfoStep(id="step_2", text="Second", metadata={"guide_rect": (0.0, 1.0, 0.0, 1.0)}),
            ],
        )
        root = QWidget()
        canvas = FakeCanvas(root)
        driver, manager, _root, _overlay = make_visible_driver(course, bus, tmp_path, root=root)

        driver._tick()  # step_1 — no guide, skipped
        manager.next_step()
        driver._tick()  # step_2 — has guide_rect, must draw

        assert canvas.guide_calls == [manager.current_step]

    def test_leaving_a_guide_bearing_step_clears_it_exactly_once(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(
                    id="step_1",
                    text="First",
                    next_step_id="step_2",
                    metadata={"guide_rect": (0.0, 1.0, 0.0, 1.0)},
                ),
                InfoStep(id="step_2", text="Second", next_step_id="step_3"),
                InfoStep(id="step_3", text="Third"),
            ],
        )
        root = QWidget()
        canvas = FakeCanvas(root)
        driver, manager, _root, _overlay = make_visible_driver(course, bus, tmp_path, root=root)

        driver._tick()  # step_1 — has guide_rect, must draw
        step_1 = manager.current_step
        manager.next_step()
        driver._tick()  # step_2 — no guide, but one was active — must clear
        step_2 = manager.current_step
        manager.next_step()
        driver._tick()  # step_3 — no guide, none active — must NOT touch the canvas again

        # The clear is `set_tutorial_guide(step_2)`, not `(None)` — an
        # ordinary transition always passes the real current step (as it
        # did before this fix); FlowCanvas.set_tutorial_guide() itself
        # already treats "no guide metadata on this step" as "draw
        # nothing," which clears the previous step's patches. Only
        # review-mode enter/exit and course-end explicitly pass None.
        assert canvas.guide_calls == [step_1, step_2]


class TestScrollTargetForwarding:
    """A step with allow_scroll=True must let the user scroll a sidebar
    QScrollArea even while the overlay's dim mask covers everywhere outside
    the spotlighted control — see TutorialOverlay.wheelEvent()'s docstring
    for the hit-testing hack this replaced (it silently forwarded nothing).
    """

    @staticmethod
    def _make_scrollable_sidebar() -> tuple[QScrollArea, QSlider]:
        """A tall control inside a short QScrollArea, mirroring
        PopulationAnalysisViewer's sidebar: the slider (the step's real
        target) is a descendant of the QScrollArea, not the QScrollArea
        itself.
        """
        content = QWidget()
        layout = QVBoxLayout(content)
        slider = QSlider()
        slider.setObjectName("SomeParamSlider")
        layout.addWidget(slider)
        spacer = QWidget()
        spacer.setFixedHeight(2000)  # forces real scrollable range
        layout.addWidget(spacer)

        scroll_area = QScrollArea()
        scroll_area.setWidget(content)
        scroll_area.setFixedHeight(100)
        scroll_area.verticalScrollBar().setRange(0, 1000)
        return scroll_area, slider

    def test_find_scroll_area_ancestor_walks_up_to_nearest_scroll_area(self, bus, tmp_path):
        scroll_area, slider = self._make_scrollable_sidebar()
        driver, _manager, _root, _overlay = make_visible_driver(
            Course(id="c1", title="T", steps=[InfoStep(id="s", text="x")]), bus, tmp_path
        )

        assert driver._find_scroll_area_ancestor(slider) is scroll_area

    def test_find_scroll_area_ancestor_returns_none_without_one(self, bus, tmp_path):
        driver, _manager, _root, _overlay = make_visible_driver(
            Course(id="c1", title="T", steps=[InfoStep(id="s", text="x")]), bus, tmp_path
        )
        orphan = QSlider()

        assert driver._find_scroll_area_ancestor(orphan) is None

    def test_update_targets_sets_scroll_target_only_when_step_allows_it(self, bus, tmp_path):
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(
                    id="scrollable",
                    text="x",
                    target_widget_names=["SomeParamSlider"],
                    allow_scroll=True,
                    next_step_id="not_scrollable",
                ),
                InfoStep(
                    id="not_scrollable",
                    text="x",
                    target_widget_names=["SomeParamSlider"],
                ),
            ],
        )
        root = QWidget()
        scroll_area, slider = self._make_scrollable_sidebar()
        scroll_area.setParent(root)
        root.show()  # isVisible() requires the whole ancestor chain to be shown
        driver, manager, _root, overlay = make_visible_driver(course, bus, tmp_path, root=root)

        # _tick(), not _update_targets() directly: wheelEvent() also reads
        # overlay.current_step, which only render_step() (called from
        # _handle_step_changed(), itself only reached via _tick()) sets.
        driver._tick()
        assert overlay._scroll_target is scroll_area.viewport()

        manager.next_step()  # -> not_scrollable (allow_scroll defaults False)
        driver._tick()
        assert overlay._scroll_target is None

    def test_wheel_event_forwarded_to_scroll_target_actually_scrolls_it(self, bus, tmp_path):
        """End-to-end: a real QWheelEvent delivered to the overlay must move
        the real scroll area's scrollbar, not just resolve the right widget.
        """
        course = Course(
            id="c1",
            title="T",
            steps=[
                InfoStep(
                    id="scrollable",
                    text="x",
                    target_widget_names=["SomeParamSlider"],
                    allow_scroll=True,
                )
            ],
        )
        root = QWidget()
        scroll_area, slider = self._make_scrollable_sidebar()
        scroll_area.setParent(root)
        root.show()  # isVisible() requires the whole ancestor chain to be shown
        # QScrollArea recomputes its scrollbar range from real widget
        # geometry during layout, which only runs once the event loop gets
        # to process the pending show/resize events queued by show() above.
        QApplication.processEvents()
        driver, manager, _root, overlay = make_visible_driver(course, bus, tmp_path, root=root)
        driver._tick()  # sets overlay.current_step + overlay._scroll_target
        assert overlay._scroll_target is scroll_area.viewport()
        assert overlay.current_step is manager.current_step

        bar = scroll_area.verticalScrollBar()
        assert bar.maximum() > 0, "the tall spacer must have produced real scrollable range"
        bar.setValue(0)
        wheel_event = QWheelEvent(
            QPointF(0, 0),
            QPointF(0, 0),
            QPoint(0, 0),
            QPoint(0, -120),  # negative angleDelta.y == scroll down
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        overlay.wheelEvent(wheel_event)

        assert bar.value() != 0, "scrolling over the dimmed overlay must move the real sidebar"


class TestTargetsInOtherWindows:
    """A step can target a widget in a separate top-level window (e.g. the
    SDK Preferences dialog) — it's found and mapped in so Cyto and the
    bubble move out from behind that window.
    """

    def test_finds_visible_widget_in_another_top_level_window(self, bus, tmp_path):
        course = Course(id="c1", title="T", steps=[InfoStep(id="s", text="x", target_widget_names=["NavInDialog"])])
        driver, _manager, _banners = make_driver(course, bus, tmp_path)

        dialog = QWidget()
        dialog.setObjectName("SomeDialog")
        nav = QWidget(dialog)
        nav.setObjectName("NavInDialog")
        dialog.show()
        try:
            # The containing window comes along too, so Cyto avoids all of it.
            assert driver._find_in_other_windows("NavInDialog") == [nav, dialog]
            assert driver._find_in_other_windows("SomeDialog") == [dialog]
            dialog.hide()
            assert driver._find_in_other_windows("NavInDialog") == []
        finally:
            dialog.close()


class TestSpotlightCompanions:
    """A target's `tutorial_spotlight_with` companions (the "X:" label in
    front of an axis dropdown) share its spotlight hole.
    """

    @staticmethod
    def _labelled_combo(parent: QWidget, x: int) -> tuple[QWidget, QWidget]:
        panel = QWidget(parent)
        panel.setGeometry(x, 0, 200, 30)
        label = QWidget(panel)
        label.setObjectName("AxisLabel")
        label.setGeometry(0, 0, 20, 30)
        combo = QWidget(panel)
        combo.setObjectName("AxisCombo")
        combo.setGeometry(30, 0, 100, 30)
        combo.setProperty("tutorial_spotlight_with", "AxisLabel")
        return label, combo

    def test_label_and_dropdown_are_spotlit_as_one_hole(self, bus, tmp_path):
        course = Course(id="c1", title="T", steps=[InfoStep(id="s", text="x", target_widget_names=["AxisCombo"])])
        root = QWidget()
        root.resize(800, 600)
        # Two copies of the panel: each dropdown pairs with its own label.
        self._labelled_combo(root, 0)
        self._labelled_combo(root, 400)
        driver, manager, root, overlay = make_visible_driver(course, bus, tmp_path, root=root)
        overlay.setGeometry(root.rect())
        root.show()
        try:
            driver._update_targets(manager.current_step)
            assert overlay.target_rects == [QRect(0, 0, 130, 30), QRect(400, 0, 130, 30)]
        finally:
            root.close()

    def test_hidden_companion_is_left_out(self, bus, tmp_path):
        course = Course(id="c1", title="T", steps=[InfoStep(id="s", text="x", target_widget_names=["AxisCombo"])])
        root = QWidget()
        root.resize(800, 600)
        label, _combo = self._labelled_combo(root, 0)
        label.hide()
        driver, manager, root, overlay = make_visible_driver(course, bus, tmp_path, root=root)
        overlay.setGeometry(root.rect())
        root.show()
        try:
            driver._update_targets(manager.current_step)
            assert overlay.target_rects == [QRect(30, 0, 100, 30)]
        finally:
            root.close()


def test_pause_button_reaches_the_panels_pause_hook():
    from PySide6.QtWidgets import QMainWindow

    from karcytics_sdk.plugin.academy_driver import build_academy_overlay

    class Panel(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.pauses = 0

        def on_academy_pause_requested(self) -> None:
            self.pauses += 1

    window = QMainWindow()
    panel = Panel()
    window.setCentralWidget(panel)
    overlay = build_academy_overlay(window, panel)
    overlay.set_pausable(True)

    overlay.btn_pause.click()

    assert panel.pauses == 1
    window._academy_driver._timer.stop()


class _ContextValidator(IValidator):
    """Passes once the context says the right tab is open; explains itself otherwise."""

    def __init__(self) -> None:
        self.seen: list[tuple] = []

    def validate(self, app_state):
        return self.check(app_state, None)

    def check(self, app_state, context=None):
        self.seen.append((app_state, context))
        return context is not None and context["tab"] == "Gating"

    def describe(self, app_state, context=None):
        return ValidationFailure(reason=f"Open Gating, not {context['tab']}")


class TestAcademyContext:
    def test_validators_receive_the_context_and_state_only_ones_still_work(self, bus, tmp_path):
        validator = _ContextValidator()
        course = Course(
            id="ctx",
            title="T",
            steps=[
                VerificationStep(id="check", text="...", validator=validator, on_success_step_id="done"),
                InfoStep(id="done", text="Done"),
            ],
        )
        driver, manager, banners = make_driver(course, bus, tmp_path)
        context = {"tab": "Statistics"}
        driver._context_provider = lambda: context

        driver._poll_verification_step(manager.current_step)
        assert manager.current_step.id == "check"
        assert banners[0][0] == "Open Gating, not Statistics"

        context["tab"] = "Gating"
        driver._poll_verification_step(manager.current_step)
        assert manager.current_step.id == "done"
        assert [c for _, c in validator.seen] == [{"tab": "Gating"}, {"tab": "Gating"}]  # same dict, mutated

    def test_a_state_only_validator_is_checked_through_validate(self):
        class StateOnly(IValidator):
            def validate(self, app_state):
                return app_state == "ok"

        assert StateOnly().check("ok", context={"ignored": True}) is True
        assert StateOnly().describe("bad", context=None) is None

    def test_plugin_base_has_no_context_by_default(self):
        from karcytics_sdk.plugin import PluginBase

        assert PluginBase.academy_context(object()) is None  # type: ignore[arg-type]  # the default ignores self


class CountingValidator(IValidator):
    """Passes once `done` is set; counts its checks, and how often it was asked for a reason."""

    def __init__(self, done: bool = False) -> None:
        self.done = done
        self.checks = 0
        self.described = 0

    def validate(self, app_state: Any) -> bool:
        self.checks += 1
        return self.done

    def describe_failure(self, app_state: Any) -> ValidationFailure | None:
        self.described += 1
        return None


class TestQuickCheck:
    """A finished step moves on at once; failures keep their unhurried pace."""

    @pytest.fixture
    def validator(self) -> CountingValidator:
        return CountingValidator()

    @pytest.fixture
    def running(self, bus, tmp_path, validator):
        course = Course(
            id="quick",
            title="T",
            steps=[
                VerificationStep(
                    id="do_it",
                    text="Do it",
                    validator=validator,
                    on_success_step_id="done",
                    allow_interaction=True,
                ),
                InfoStep(id="done", text="Done"),
            ],
        )
        driver, manager, _root, _overlay = make_visible_driver(course, bus, tmp_path)
        driver._timer.stop()  # the tests tick by hand
        return driver, manager

    def test_a_finished_step_moves_on_within_two_ticks(self, running, validator):
        driver, manager = running
        for _ in range(5):
            driver._tick()
        validator.done = True
        driver._tick()
        driver._tick()
        assert manager.current_step.id == "done"

    def test_a_quick_look_never_asks_what_went_wrong(self, running, validator):
        driver, _manager = running
        for _ in range(20):
            driver._tick()
        assert validator.checks > 5
        assert validator.described == 0
        driver._tick()
        assert validator.described == 1

    def test_a_step_already_done_stays_up_to_be_read(self, running, validator):
        driver, manager = running
        validator.done = True
        for _ in range(20):
            driver._tick()
        assert manager.current_step.id == "do_it"
        driver._tick()
        assert manager.current_step.id == "done"

    def test_a_drag_is_not_judged_until_it_ends(self, running, validator, monkeypatch):
        driver, manager = running
        driver._tick()
        buttons = Qt.MouseButton.LeftButton
        monkeypatch.setattr(QApplication, "mouseButtons", staticmethod(lambda: buttons))
        validator.done = True
        for _ in range(5):
            driver._tick()
        assert manager.current_step.id == "do_it"
        buttons = Qt.MouseButton.NoButton
        driver._tick()
        driver._tick()
        assert manager.current_step.id == "done"

    def test_a_slow_validator_is_asked_less_often(self, running, validator, monkeypatch):
        driver, _manager = running
        clock = iter(range(1000))  # every check takes a second
        monkeypatch.setattr("karcytics_sdk.plugin.academy_checks.time.perf_counter", lambda: next(clock))
        for _ in range(20):
            driver._tick()
        assert validator.checks == 1

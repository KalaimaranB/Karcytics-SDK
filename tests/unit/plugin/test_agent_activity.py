"""AgentActivity: the assistant's steps, kept so a window can show what is happening."""

from __future__ import annotations

from karcytics_sdk.plugin.agent import ASKING, DONE, FAILED, RUNNING, AgentEvent
from karcytics_sdk.plugin.agent_activity import RECENT_KEPT, AgentActivity, Doing


def _event(phase, title="Looking", changes=False, note="", seconds=0.0):
    return AgentEvent("look", title, "read", phase, changes, seconds, note)


def test_nothing_is_happening_before_the_first_call(qapp):
    activity = AgentActivity()
    assert not activity.busy and not activity.waiting
    assert activity.recent == [] and activity.changes_since_seen == 0


def test_a_running_call_is_busy_and_a_finished_one_is_not(qapp):
    activity = AgentActivity()
    activity.watch(_event(RUNNING))
    assert activity.busy and not activity.waiting
    activity.watch(_event(DONE, seconds=1.5))
    assert not activity.busy
    assert [d.title for d in activity.recent] == ["Looking"]
    assert activity.recent[0].seconds == 1.5


def test_waiting_for_permission_is_its_own_state(qapp):
    activity = AgentActivity()
    activity.watch(_event(RUNNING, "Cutting", changes=True))
    activity.watch(_event(ASKING, "Cutting", changes=True, note="May the assistant cut?"))
    assert activity.busy and activity.waiting
    assert activity.now is not None and activity.now.note == "May the assistant cut?"
    activity.watch(_event(RUNNING, "Cutting", changes=True))
    assert activity.busy and not activity.waiting


def test_the_newest_finished_call_comes_first_and_only_twenty_are_kept(qapp):
    activity = AgentActivity()
    for n in range(RECENT_KEPT + 5):
        activity.watch(_event(DONE, title=f"Call {n}"))
    assert len(activity.recent) == RECENT_KEPT
    assert activity.recent[0].title == f"Call {RECENT_KEPT + 4}"


def test_only_changes_that_went_through_are_counted_until_they_are_seen(qapp):
    activity = AgentActivity()
    activity.watch(_event(DONE, "Looking"))  # a call that only looked changes nothing
    activity.watch(_event(FAILED, "Cutting", changes=True, note="no sample"))  # nothing came of it
    assert activity.changes_since_seen == 0
    activity.watch(_event(DONE, "Cutting", changes=True))
    activity.watch(_event(DONE, "Cutting again", changes=True))
    assert activity.changes_since_seen == 2
    activity.seen()
    assert activity.changes_since_seen == 0


def test_every_step_reaches_a_watcher_with_the_state_already_brought_up_to_date(qapp):
    """An indicator's slot must never read stale state, so the activity updates itself first."""
    activity = AgentActivity()
    seen: list[tuple[Doing, bool]] = []
    activity.moved.connect(lambda doing: seen.append((doing, activity.busy)))
    activity.watch(_event(RUNNING))
    activity.watch(_event(DONE))
    assert [(d.phase, busy) for d, busy in seen] == [(RUNNING, True), (DONE, False)]


def test_an_activity_takes_the_place_of_the_watcher_an_assistant_reports_to(qapp):
    """`AgentActions.watching(activity.watch)` is the whole wiring a module needs."""
    from karcytics_sdk.plugin.agent import AgentActions

    actions = AgentActions()
    actions.add(
        "look",
        lambda: "fine",
        description="Look at it.",
        title="Looking",
        input_schema={"type": "object", "properties": {}},
    )
    activity = AgentActivity()
    actions.watching(activity.watch)
    actions.run("look")
    assert [d.phase for d in activity.recent] == [DONE]
    assert activity.recent[0].title == "Looking"


def test_the_window_stays_lit_while_a_background_run_goes_on(qapp):
    """A long action is over in a millisecond as a *call*: all it does is start the work.

    Without following the job, the indicator goes dark exactly when the run begins, which
    is the one time anybody needs it.
    """
    from karcytics_sdk.plugin.agent_jobs import AgentJobs

    activity, jobs = AgentActivity(), AgentJobs()
    activity.follow(jobs)

    activity.watch(_event(RUNNING, title="Sweep"))
    job = jobs.create("Sweep")
    activity.watch(_event(DONE, title="Sweep"))

    assert activity.busy, "the sweep itself is still running"
    assert activity.now is not None and activity.now.title == "Sweep"

    job.finish({"findings": []})

    assert not activity.busy


def test_one_run_ending_does_not_hide_another_still_going(qapp):
    from karcytics_sdk.plugin.agent_jobs import AgentJobs

    activity, jobs = AgentActivity(), AgentJobs()
    activity.follow(jobs)
    first, second = jobs.create("Sweep"), jobs.create("Quality checks")

    first.finish({})

    assert activity.busy and activity.now is not None
    assert activity.now.title == "Quality checks"

    second.finish({})

    assert not activity.busy


def test_a_run_that_changes_the_analysis_says_so_while_it_runs(qapp):
    from karcytics_sdk.plugin.agent_jobs import AgentJobs

    activity, jobs = AgentActivity(), AgentJobs()
    activity.follow(jobs)

    jobs.create("Clustering", changes=True)

    assert activity.now is not None and activity.now.changes

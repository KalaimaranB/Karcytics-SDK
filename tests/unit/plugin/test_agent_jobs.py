"""Long assistant jobs: start at once, follow with get_job, stop with cancel_job."""

from __future__ import annotations

import json
import threading

from karcytics_sdk.plugin.agent import AgentActions, AgentImage, AgentResult
from karcytics_sdk.plugin.agent_jobs import KEEP_FINISHED, AgentJobs
from karcytics_sdk.plugin.agent_policy import AgentPolicy


def _json(result, part=0):
    assert result["isError"] is False, result
    return json.loads(result["content"][part]["text"])


def _module():
    actions = AgentActions()
    actions.group("clustering", "Clustering", "Long runs.")
    started = {}

    @actions.action(
        kind="compute",
        group="clustering",
        input_schema={"type": "object", "properties": {"population": {"type": "string"}}},
    )
    def run_clustering(ctx, population: str):
        """Cluster a population in the background."""
        job = ctx.jobs.create(f"Clustering {population}")
        stopped = threading.Event()
        job.on_cancel(stopped.set)
        started["job"], started["stopped"] = job, stopped
        return job.started()

    return actions, started


def test_job_actions_appear_only_with_a_compute_action():
    assert "get_job" not in AgentActions()
    actions, _ = _module()
    assert {"get_job", "cancel_job"} <= set(actions.names())
    kinds = {d["name"]: d["kind"] for d in actions.describe()}
    assert kinds["get_job"] == "read" and kinds["cancel_job"] == "compute"


def test_a_job_reports_progress_then_its_result():
    actions, started = _module()
    job_id = _json(actions.run("run_clustering", {"population": "T cells"}))["job_id"]
    job = started["job"]

    running = _json(actions.run("get_job", {"job_id": job_id}))
    assert running["status"] == "running" and running["poll_after_s"] > 0

    # The module's worker reports from its own thread.
    worker = threading.Thread(target=lambda: job.progress(0.4, "graph built"))
    worker.start()
    worker.join()
    halfway = _json(actions.run("get_job", {"job_id": job_id}))
    assert (halfway["progress"], halfway["message"]) == (0.4, "graph built")

    job.finish(AgentResult([{"clusters": 7}, AgentImage(b"png")]))
    done = actions.run("get_job", {"job_id": job_id})
    assert _json(done)["status"] == "done"
    assert _json(done, 1) == {"clusters": 7}
    assert done["content"][2]["type"] == "image"


def test_pictures_stay_out_when_the_user_does_not_share_them():
    actions, started = _module()
    job_id = _json(actions.run("run_clustering", {"population": "x"}))["job_id"]
    started["job"].finish(AgentResult(["summary", AgentImage(b"png")]))
    result = actions.run("get_job", {"job_id": job_id}, policy=AgentPolicy(pictures=False))
    assert all(item["type"] == "text" for item in result["content"])


def test_cancel_runs_the_modules_own_stop_once():
    actions, started = _module()
    job_id = _json(actions.run("run_clustering", {"population": "x"}))["job_id"]
    first = _json(actions.run("cancel_job", {"job_id": job_id}))
    assert first["status"] == "cancelled" and first["cancelled_now"] is True
    assert started["stopped"].is_set()
    assert _json(actions.run("cancel_job", {"job_id": job_id}))["cancelled_now"] is False
    started["job"].finish("late")  # a worker finishing after the cancel changes nothing
    assert _json(actions.run("get_job", {"job_id": job_id}))["status"] == "cancelled"


def test_a_failed_job_says_why():
    actions, started = _module()
    job_id = _json(actions.run("run_clustering", {"population": "x"}))["job_id"]
    started["job"].fail(RuntimeError("too few events"))
    report = _json(actions.run("get_job", {"job_id": job_id}))
    assert report["status"] == "failed" and "too few events" in report["error"]


def test_an_unknown_job_names_the_running_ones():
    actions, _ = _module()
    _json(actions.run("run_clustering", {"population": "x"}))
    assert "job1" in _json(actions.run("get_job", {"job_id": "job99"}))["error"]


def test_compute_actions_and_their_jobs_are_refused_in_read_only():
    actions, _ = _module()
    read_only = AgentPolicy(access="read")
    names = {d["name"] for d in actions.describe(read_only)}
    assert "run_clustering" not in names and "cancel_job" not in names
    assert "get_job" in names


def test_old_finished_jobs_are_forgotten_running_ones_never():
    jobs = AgentJobs()
    running = jobs.create("long")
    for i in range(KEEP_FINISHED + 5):
        jobs.create(f"quick {i}").finish(i)
    assert jobs.get(running.job_id) is running
    assert jobs.get("job2") is None  # the oldest finished one
    assert sum(1 for i in range(1, KEEP_FINISHED + 7) if jobs.get(f"job{i}")) == KEEP_FINISHED + 1

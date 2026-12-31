"""With sample names hidden, no real name reaches the assistant, however an action comes to mention it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from karcytics_sdk.plugin.agent import AgentActionError, AgentActions, AgentImage, AgentResult
from karcytics_sdk.plugin.agent_policy import AgentPolicy, SampleAliases

HIDDEN = AgentPolicy(hide_sample_names=True)
SAMPLES = ("Tube A.fcs", "Jane Doe.fcs")
ANY_ARGUMENTS = {"type": "object", "properties": {}, "additionalProperties": True}


def _actions(names=SAMPLES) -> AgentActions:
    actions = AgentActions()
    actions.sample_names = lambda: list(names)
    return actions


def _run(handler, arguments=None, *, actions=None, policy=HIDDEN, **declared):
    actions = _actions() if actions is None else actions
    actions.add("probe", handler, description="d", **{"input_schema": ANY_ARGUMENTS, **declared})
    return actions.run("probe", arguments, policy=policy)


def _all_text(result) -> str:
    return json.dumps(result, ensure_ascii=False)


def _hidden_aliases(*names: str) -> SampleAliases:
    aliases = SampleAliases()
    aliases.hidden = True
    aliases.register(names)
    return aliases


# ---- what comes back ------------------------------------------------------------


def test_text_keys_and_nested_values_are_aliased():
    value = {"Tube A.fcs": {"file": "Jane Doe.fcs", "rows": [("Tube A.fcs", 3), {"Jane Doe.fcs": None}]}}
    result = _run(lambda: value)
    assert json.loads(result["content"][0]["text"]) == {"S1": {"file": "S2", "rows": [["S1", 3], {"S2": None}]}}


def test_values_that_only_become_text_when_sent_are_aliased():
    np = pytest.importorskip("numpy")
    value = {"path": Path("/data/Tube A.fcs"), "set": {"Jane Doe.fcs"}, "array": np.array(["Tube A.fcs"])}
    result = _run(lambda: value)
    # str(Path) spells the separator the platform's own way; what is being tested is that the
    # name inside it is aliased, not how Windows writes a path.
    assert json.loads(result["content"][0]["text"]) == {
        "path": str(Path("/data/S1")),
        "set": ["S2"],
        "array": ["S1"],
    }


def test_every_part_of_a_result_is_aliased_and_pictures_pass():
    result = _run(lambda: AgentResult(["About Tube A.fcs", AgentImage(b"png"), {"of": "Jane Doe.fcs"}]))
    assert [item.get("text") for item in result["content"]] == ["About S1", None, '{"of":"S2"}']


def test_keys_that_would_become_the_same_are_both_kept():
    result = _run(lambda: {"Tube A.fcs": 1, "S1": 2})
    assert json.loads(result["content"][0]["text"]) == {"S1": 1, "S1 (2)": 2}


@pytest.mark.parametrize("error", [AgentActionError("No gate on Tube A.fcs."), KeyError("Tube A.fcs")])
def test_errors_are_aliased(error):
    def fail():
        raise error

    result = _run(fail)
    assert result["isError"] is True
    assert "Tube A" not in _all_text(result) and "S1" in _all_text(result)


def test_a_result_that_cannot_be_sent_does_not_leak():
    class Awkward:
        def tolist(self):
            raise ValueError("Tube A.fcs is broken")

    result = _run(Awkward)
    assert result["isError"] is True
    assert "Tube A" not in _all_text(result)


def test_validation_messages_are_aliased():
    schema = {"type": "object", "properties": {"sample": {"enum": list(SAMPLES)}}}
    result = _run(lambda sample: None, {"sample": "x", "Tube A.fcs": 1}, input_schema=schema)
    assert result["isError"] is True
    assert "Tube A" not in _all_text(result) and "Jane" not in _all_text(result)


def test_jobs_are_aliased_in_their_title_progress_result_and_error():
    actions = _actions()
    jobs = []

    @actions.action(kind="compute")
    def cluster(ctx):
        """Start."""
        jobs.append(ctx.jobs.create("Clustering Tube A.fcs"))
        return jobs[-1].started()

    def ask(name, job):
        return _all_text(actions.run(name, {"job_id": job.job_id}, policy=HIDDEN))

    texts = [_all_text(actions.run("cluster", policy=HIDDEN)) for _ in range(3)]
    done, failed, stopped = jobs
    done.progress(0.5, "reading Jane Doe.fcs")
    texts.append(ask("get_job", done))
    done.finish({"Jane Doe.fcs": 7})
    failed.fail("Jane Doe.fcs has too few events")
    texts += [ask("get_job", done), ask("get_job", failed), ask("cancel_job", stopped)]

    assert not [text for text in texts if "Tube A" in text or "Jane" in text]
    assert "S2" in texts[4] and "S2" in texts[5]


def test_names_shown_changes_nothing():
    actions = _actions()
    actions.sample_names = lambda: pytest.fail("not needed when names are shown")
    result = _run(lambda: {"Tube A.fcs": 1}, actions=actions, policy=AgentPolicy())
    assert result["content"][0]["text"] == '{"Tube A.fcs":1}'


# ---- where the names come from --------------------------------------------------


def test_samples_are_numbered_in_order_before_the_handler_runs():
    result = _run(lambda ctx: [ctx.real_sample("S1"), ctx.sample_name("Jane Doe.fcs")])
    assert result["content"][0]["text"] == '["S1","S2"]'


def test_a_sample_the_action_adds_is_hidden_too():
    names = list(SAMPLES)

    def load():
        names.append("John Roe.fcs")
        return "Loaded John Roe.fcs"

    actions = _actions()
    actions.sample_names = lambda: names
    assert _run(load, actions=actions)["content"][0]["text"] == "Loaded S3"


def test_nothing_runs_when_the_samples_cannot_be_listed():
    def broken():
        yield "Tube A.fcs"
        raise RuntimeError("Jane Doe.fcs is gone")

    called = []
    actions = _actions()
    actions.sample_names = broken
    result = _run(lambda: called.append(1), actions=actions)
    assert result["isError"] is True
    assert called == []
    assert "Jane" not in _all_text(result) and "Tube A" not in _all_text(result)


def test_a_result_is_withheld_when_the_samples_cannot_be_listed_after_it():
    actions = _actions()

    def broken():
        raise RuntimeError("Jane Doe.fcs is gone")

    def handler():
        actions.sample_names = broken
        return "New.fcs"

    result = _run(handler, actions=actions)
    assert result["isError"] is True
    assert "New.fcs" not in _all_text(result) and "Jane" not in _all_text(result)
    assert "may have been carried out" in _all_text(result)


def test_the_user_is_asked_with_the_real_name():
    asked = []
    actions = _actions()
    actions.add(
        "delete",
        lambda: "Deleted from Tube A.fcs",
        description="d",
        kind="change",
        confirm=lambda: "Delete the gates of Tube A.fcs?",
    )
    result = actions.run("delete", policy=HIDDEN, confirmer=lambda question: asked.append(question) or True)
    assert asked == ["Delete the gates of Tube A.fcs?"]
    assert result["content"][0]["text"] == "Deleted from S1"


def test_another_call_during_the_question_does_not_show_the_names():
    actions = _actions()
    actions.add("look", lambda: "x", description="d")
    actions.add("change", lambda ctx: ctx.sample_name("Tube A.fcs"), description="d", kind="change", confirm=True)

    def confirmer(_question):
        actions.run("look", policy=AgentPolicy())
        return True

    result = actions.run("change", policy=HIDDEN, confirmer=confirmer)
    assert result["content"][0]["text"] == "S1"


# ---- replacing names in text ----------------------------------------------------


def test_a_short_name_leaves_other_words_alone():
    aliases = _hidden_aliases("A", "CD4")
    assert (
        aliases.redact("A gate on BSA for A, A_1 and A.fcs; CD45 CD4")
        == "S1 gate on BSA for S1, S1_1 and S1.fcs; CD45 S2"
    )


def test_letters_of_any_script_count_as_part_of_a_word():
    assert _hidden_aliases("caf").redact("café caf") == "café S1"


def test_the_longest_name_wins():
    assert _hidden_aliases("Tube", "Tube 1", "Tube 1.fcs").redact("Tube 1.fcs, Tube 1, Tube") == "S3, S2, S1"


def test_an_alias_is_never_rewritten():
    """A sample really called S1 must not swallow the alias another sample got."""
    aliases = _hidden_aliases("Tube", "S1", "S3")
    shown = aliases.redact("Tube, S1, S3")
    assert shown == "S2, S4, S5"
    assert aliases.redact(shown) == shown
    assert [aliases.real_for(alias) for alias in ("S2", "S4", "S5")] == ["Tube", "S1", "S3"]


def test_known_samples_keep_their_alias_when_more_are_added():
    aliases = _hidden_aliases("b", "a")
    aliases.register(["c", "a", "b"])
    assert [aliases.name_for(name) for name in "abc"] == ["S2", "S1", "S3"]


def test_blank_names_and_pattern_characters_are_harmless():
    assert _hidden_aliases("", " ", "CD4+ (1).fcs").redact("a b CD4+ (1).fcs") == "a b S2"


@pytest.mark.parametrize("name", ["Zoé.fcs", "a\\b.fcs", 'say "hi".fcs', 'it\'s "odd".fcs'])
def test_escaped_forms_of_a_name_are_found(name):
    text = f"{name} | {name!r} | {json.dumps(name)}"
    shown = _hidden_aliases(name).redact(text)
    assert shown.count("S1") == 3

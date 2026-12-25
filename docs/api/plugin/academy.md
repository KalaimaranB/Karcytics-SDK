# Academy: Roadmaps, Challenges and Datasets

A module teaches through the Academy: **courses** walk the learner through steps (`Course` in `karcytics_sdk.plugin.tutorial_models`), **challenges** set a problem and check the answers, and **roadmaps** arrange both into learning paths that the Hub draws as a map. All three are declared in the module's own code; the Hub only reads what the module ships and what the learner's progress records.

## Roadmaps

`karcytics_sdk.academy.roadmaps` (no Qt, so the Hub reads it too) describes a roadmap as stages (one trunk, any number of parallel tracks, a capstone) of nodes (a course or a challenge id), with completion rules such as "any 3 of AX1–AX4" (`Needs`).

```python
from karcytics_sdk.academy.roadmaps import Needs, Node, Roadmap, Stage, write_manifest

trunk = Stage("trunk", "Fundamentals", kind="trunk", icon="foundation", nodes=(Node("course_1", "Basics", short="Basics", icon="lens"),))
track = Stage(
    "conventional",
    "Conventional",
    requires=("trunk",),
    badge="Conventional Specialist",
    nodes=(Node("a1", "Clustering"), Node("ax1", "Who responded?", kind="challenge", status="planned")),
    complete_when=Needs(("a1", Needs(("ax1",), count=1))),
)
roadmap = Roadmap("my.expert", "My Expert", "my_module", stages=(trunk, track), badge="Expert")
```

- `with_courses(roadmap, courses)` fills each ready course node's title, description, time and badge from its `Course`, so they are written once.
- `with_icons(roadmap, folder)` (`karcytics_sdk.academy.icons`) inlines each named icon from a folder of small SVGs; `check_icon()` admits only plain SVG.
- `write_manifest()` writes `academy/roadmaps.json` into the package, and the plugin manifest names it with `academy_roadmaps` in `[tool.karcytics.plugin]`. Keep it in step with the code with a test that regenerates and compares it.
- `read_progress()` and `evaluate()` turn the learner's `progress.json` into node states (done, in progress, available, locked, planned) and stage states (locked, open, complete).

## Challenges

`karcytics_sdk.plugin.challenges`: a `Challenge` has a `brief` (the scenario) and tasks the learner answers in any order, in the ordinary UI. Each `ChallengeTask` has an `IAnswerChecker`:

| Checker | The learner | Right when |
| --- | --- | --- |
| `ChoiceAnswer(choices, correct)` | picks an option (or several) | exactly the correct ones are picked |
| `NumberInBand(low, high, unit)` | types a number | it falls in the band; "12,5 %" and "3e4" are read |
| `StateCheck(validator)` | does it in the workspace | the `IValidator` passes (its failure reason is shown) |
| `ArtifactCheck(check_file, suffixes)` | picks a file they exported | `check_file(path)` says so |

```python
from karcytics_sdk.plugin.challenges import Challenge, ChallengeTask, ChoiceAnswer, NumberInBand

CHALLENGE = Challenge(
    id="my_challenge_hidden_population",
    title="The population nobody gated",
    brief="A collaborator swears there is a rare population in these files...",
    datasets=["academy-lsr2"],
    tasks=[
        ChallengeTask("share", "What share of live cells is it?", NumberInBand(0.4, 1.2, "%"), hints=["Look past the lymphocyte gate."]),
        ChallengeTask("marker", "Which marker gives it away?", ChoiceAnswer(("CD3", "CD56", "CD19"), frozenset({1}))),
    ],
)
```

Bands come from the spread of several sensible reference solutions, because learners' gates differ; never from one run. Hints are revealed one at a time; after `reveal_after` wrong attempts the learner may see the explanation, which does not solve the task.

`AcademyManager.challenges` is the `ChallengeLog`: it records attempts (`record_attempt`), hints (`record_hint`) and reveals (`reveal`), and saves itself into `progress.json`'s `challenges` block. `Progress` reads that block, so a solved challenge is done on a roadmap and a part-solved one shows its share.

## Academy datasets

`karcytics_sdk.academy.datasets`: the data files courses and challenges use, with what anyone redistributing them must say. An `AcademyDataset` lists its files (`DatasetFile`: name, size, SHA-256, optional https URL) and its `licence`, `source`, `attribution` and `changes`. `write_datasets()` / `read_datasets()` keep the list as `academy/datasets.json` in the package; a challenge names its datasets by id (`missing_datasets()` finds any that aren't listed), and `file_matches()` checks a downloaded file (size first, then hash).

## The HQ export

`karcytics-sdk academy-export <repo>` reads every course from source without running it, and adds the roadmaps and datasets the module ships, for the admin portal's Academy review.

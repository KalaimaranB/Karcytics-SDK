# Academy: Roadmaps, Challenges and Datasets

A module teaches through the Academy: **courses** walk the learner through steps (`Course` in `karcytics_sdk.plugin.tutorial_models`), **challenges** set a problem and check the answers, and **roadmaps** arrange both into learning paths that the Hub draws as a map. All three are declared in the module's own code; the Hub only reads what the module ships and what the learner's progress records.

## Roadmaps

`karcytics_sdk.academy.roadmaps` (no Qt, so the Hub reads it too) describes a roadmap as stages (one trunk, any number of parallel tracks, a capstone) of nodes (a course or a challenge id), with completion rules such as "any 3 of AX1–AX4" (`Needs`).

```python
from karcytics_sdk.academy.roadmaps import Needs, Node, Roadmap, Stage, write_manifest

trunk = Stage(
    "trunk",
    "Fundamentals",
    kind="trunk",
    icon="foundation",
    nodes=(Node("course_1", "Basics", short="Basics", icon="lens"),),
)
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
- `read_progress()` and `evaluate()` turn the learner's `progress.json` into node states (done, in progress, available, locked, planned) and stage states (locked, open, complete). Progress lives in `karcytics_sdk.academy.progress`; `roadmaps` re-exports it.

### Details: the longer story

A node's `description` is its pitch. Its `details` (`karcytics_sdk.academy.details`) say the rest, as sections the Hub's side panel draws in order: the question the stage or course investigates, its goal, the theory, what it teaches in the software, its data, where it fits the story. A roadmap and a stage can have details too.

```python
from karcytics_sdk.academy.details import Detail, with_details

DETAILS = {
    "trunk": (Detail("question", "Which organ did each mystery sample come from?"),),
    "course_1": (
        Detail("goal", "Read the data as measurements."),
        Detail("theory", items=("Scatter: size and complexity", "Spillover from overlapping emission")),
        Detail("data", "Ten tubes from one LSRII run.", title="The MICB 323 set"),
    ),
}
roadmap = with_details(roadmap, DETAILS)
```

- A section is a `kind` (`question`, `goal`, `story`, `theory`, `skills`, `data`, `note`), an optional `title` (otherwise the kind's heading), and a paragraph (`text`), a list of points (`items`), or both. All plain text.
- Keep the words in their own file, by id, and add them with `with_details`: the roadmap's shape stays short to read, and an id that doesn't exist raises instead of dropping the words. `Node(..., details=(...))` inline works too.
- Limits: 16 sections each, 24 points in a section, 2,000 characters in a paragraph or point. A bad section fails when the manifest is written, not in the Hub.
- A kind the Hub doesn't know is drawn as a note, and a manifest with no details has no `details` key, so old and new Hubs and modules read each other's manifests.

### Videos: watch first (optional)

A course can have short films to watch before it (`karcytics_sdk.academy.videos`). The map draws a "▶ N min" mark on the path just before the station, the side panel lists them under "Watch first (optional)", and a click plays one in its own window. A video never locks or unlocks anything and earns no badge; once watched to the end its mark shows a tick (the Hub remembers it).

```python
from karcytics_sdk.academy.videos import Video

Node(
    "flow_course_1_fundamentals",
    videos=(Video("flow_video_cytometer", "How a cytometer sees a cell", 6, "videos/VideoA.qml"),),
)
```

- A video is an animated QML scene, not a movie file, so it is small: `scene` is its `.qml` file, relative to the manifest's folder, and must stay inside it. Beside it, by the same stem: the narration (`VideoA.m4a`), the timeline (`VideoA.timeline.json`, given to the scene as its `tl` property) and the captions (`VideoA.vtt`).
- The scene is a pure function of its `t` property (seconds). The player sets `t` from the narration's position, so pausing and seeking follow the sound.
- The scene may load only files in its own folder and Qt's own QML modules; anything else (another folder, the network) is refused.
- Sound needs QtMultimedia, which the Hub has and a module's PySide6-Essentials doesn't: in a module's own Academy, a click asks the learner to open the Academy from the Hub.
- Ship the folder as package data next to the manifest. A manifest with no videos has no `videos` key, so old Hubs read new manifests.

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
        ChallengeTask(
            "share",
            "What share of live cells is it?",
            NumberInBand(0.4, 1.2, "%"),
            hints=["Look past the lymphocyte gate."],
        ),
        ChallengeTask("marker", "Which marker gives it away?", ChoiceAnswer(("CD3", "CD56", "CD19"), frozenset({1}))),
    ],
)
```

Bands come from the spread of several sensible reference solutions, because learners' gates differ; never from one run. Hints are revealed one at a time; after `reveal_after` wrong attempts the learner may see the explanation, which does not solve the task.

`AcademyManager.challenges` is the `ChallengeLog`. A module registers its challenges there at start-up, as it registers courses:

```python
from karcytics_sdk.plugin.runtime_services import tutorial_manager

tutorial_manager.challenges.register("my_module", CHALLENGE)
```

The log records attempts (`record_attempt`), hints (`record_hint`) and reveals (`reveal`), keeps the badge and when it was earned once every task is solved (`badges()`), and saves itself into `progress.json`'s `challenges` block. `Progress` reads that block, so a solved challenge is done on a roadmap and a part-solved one shows its share.

### Running a challenge

The Academy catalog (`open_academy`) lists a module's challenges under its courses, with Start, Continue or Revisit. Picking one calls `open_challenge(panel, challenge_id)` (`karcytics_sdk.plugin.challenge_panel`):

- If the module's panel has `start_academy_challenge(challenge_id)`, that runs first: the module sets up the workspace (a workflow, the challenge's data) and then calls `show_challenge(panel, challenge_id)`.
- Otherwise the challenge panel opens straight away.

The `ChallengePanel` floats over the module panel; the learner drags it by its header or folds it to the header, so the workspace underneath stays usable. It shows the brief, "n of m solved", and a card per task with Check, Hint (one at a time) and, after enough wrong answers, Show explanation. `StateCheck` tasks read the panel's `state` and `academy_context()`, as course validators do. Everything is written to the log as it happens, so closing the panel loses nothing; when the last task is solved the panel shows the badge and emits `completed`.

A panel that also offers `academy_roadmaps()` (returning its `Roadmap`s) gets each course card in the catalog tagged with its place on the map, such as "Spectral track · B2".

### Opening from the Hub's roadmap

A station's button on the Hub's roadmap opens the module and sends it an `academy_open` request (`kind`: `"course"` or `"challenge"`, `id`). The runtime holds it until the panel exists, then calls `open_academy_item(window, panel, kind, id)`: a course continues its unfinished attempt through `resume_academy_course` or starts through `start_academy_course` (or the overlay, for a panel without the hooks); a challenge goes through `open_challenge`. A module needs nothing more than the hooks above.

### The map in the module's own Academy

The Hub's Roadmaps page (the metro map, its side panel and badge ceremony) lives here, in `karcytics_sdk.plugin.roadmap`: `RoadmapsView` is the page, `RoadmapMap` the map alone. Both draw an `InstalledRoadmap` (`karcytics_sdk.academy.installed`: the roadmap, the modules' display names and the learner's status) and emit `station_requested(module, kind, id)`; the host decides what opening a station means. `seen=` takes any `MilestoneStore` (`news`, `mark_seen`) for celebrations; without one nothing is celebrated.

A panel with an `academy_roadmaps()` hook (returning its `Roadmap`s, usually `read_manifest()` of the manifest it ships, so icons and details come along) gets two things in its Academy catalog: each course card names its place ("Spectral · B2"), and a **List / Map** switch, opening on the map. On the map a station's button opens its challenge or continues or starts its course right there (`host_module` tells the side panel not to say it opens elsewhere). Stations another module runs do nothing in the module; the Hub opens them. The module's map celebrates nothing, so a badge is celebrated once, in the Hub.

## Academy datasets

`karcytics_sdk.academy.datasets`: the data files courses and challenges use, with what anyone redistributing them must say. An `AcademyDataset` lists its files (`DatasetFile`: name, size, SHA-256, optional https URL) and its `licence`, `source`, `attribution` and `changes`. `write_datasets()` / `read_datasets()` keep the list as `academy/datasets.json` in the package; a challenge names its datasets by id (`missing_datasets()` finds any that aren't listed), and `file_matches()` checks a downloaded file (size first, then hash).

## The HQ export

`karcytics-sdk academy-export <repo>` reads every course from source without running it, and adds the roadmaps and datasets the module ships, for the admin portal's Academy review.

# Assistant Actions

What an AI assistant (Claude, or another app that speaks MCP) may do inside a module. A module declares a list of actions: a name, a description written for the assistant, a JSON Schema for the inputs, and a function. The Hub collects the actions of every open module and offers them to the assistant. The module never deals with MCP or an AI service itself.

```python
from karcytics_sdk.plugin import AgentActionError, AgentActions, AgentImage, AgentResult, run_ui_daemon


def build_agent_actions(panel):
    actions = AgentActions()

    @actions.action()
    def list_samples():
        """List the samples in this analysis, with their event counts."""
        return [{"name": s.name, "events": s.count} for s in panel.samples()]

    @actions.action(
        mutates=True,
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string", "minLength": 1}},
            "required": ["name"],
        },
    )
    def rename_sample(name):
        """Rename the selected sample."""
        if panel.selected_sample() is None:
            raise AgentActionError("No sample is selected.")
        panel.rename_selected(name)
        return f"Renamed to {name}."

    @actions.action()
    def plot_image():
        """A picture of the current plot, exactly as it is on screen."""
        return AgentResult([AgentImage.from_widget(panel.canvas, max_side=1600), panel.plot_caption()])

    return actions


run_ui_daemon(build_panel, agent_actions=build_agent_actions, plugin_id="my_module")
```

## Groups, kinds and what an action sends

Every action belongs to a **group**, has a **kind**, and says what data its results may carry. The user's choices (Preferences → AI Assistants) arrive as an `AgentPolicy` with every request. The SDK refuses what the policy forbids before your handler runs, so a module only has to declare these honestly.

A module with actions also gets an **AI Assistants** page in its own Preferences, where the user changes these choices for that module. The Hub keeps them; the module adds nothing. `window_preferences.PreferencesButton` is a gear for the module's toolbar that opens Preferences.

```python
from karcytics_sdk.plugin.agent_policy import CHANGE, NAMES, ON_REQUEST, SUMMARIES, VIEW

actions = AgentActions(guide="Plot a population first, then gate on that plot's pixels or data values.")
actions.group("gating", "Gating", "Draw, edit and remove gates.")
actions.group("samples", "Samples", "Keywords, groups and roles.", default=ON_REQUEST)

@actions.action(kind=VIEW, sends=[NAMES])
def show_plot(sample, population): ...

@actions.action(
    group="gating",
    kind=CHANGE,
    sends=[NAMES, SUMMARIES],
    confirm=lambda population: f"Delete {population} and everything gated inside it?",
)
def delete_population(ctx, population): ...
```

| | Values | Meaning |
|---|---|---|
| group default | `direct`, `on_request`, `off` | In the assistant's tool list; listed only when it asks for the group; not offered. The user can change each. `core` is declared for you. |
| `kind` | `read`, `view`, `change`, `compute`, `export` | `read` and `view` are allowed with read-only access (`view` changes only what the window shows). `export` also needs "May save files". `mutates=True` still works and means `change`. |
| `sends` | `names`, `summaries`, `pictures`, `events` | An action that sends a kind the user doesn't share is not offered. Pictures never block an action: they are dropped from the result, and the handler should skip rendering them (`ctx.policy.pictures`). |
| `confirm` | `True` or a function of the arguments returning the question | Asks the user in the module's window first (by default only for these; the user can ask for every change, or never). Deny, a timeout (60 s) or no window means the call is refused. |

`AgentActions(guide=...)` adds a `guide` action: one short paragraph per group on when to use which tool, so the descriptions themselves can stay one or two sentences.

### The context

A handler whose first parameter is `ctx` receives an `AgentContext`:

- `ctx.policy`: the `AgentPolicy` for this call (`hide_sample_names`, `keywords`/`filter_keywords()`, `pictures`, `events`, `max_events`, `max_event_channels`, …).
- `ctx.sample_name(real)` and `ctx.real_sample(given)`: when the user hides sample names, samples are `S1`, `S2`… to the assistant, numbered once per module process. Call these unconditionally; with names shown they return what they're given. Pictures that show sample names must be drawn with the aliases.
- `ctx.confirm(question)`: ask in the window from inside a handler, when the question depends on what the handler finds.

### Hidden sample names

Set `actions.sample_names` to a function that gives the real name of every sample, in the order they are listed:

```python
actions.sample_names = lambda: [s.name for s in panel.samples()]
```

When the user hides sample names, the SDK calls it before each action and numbers the samples (`S1`, `S2`…). Everything that goes back to the assistant is then cleaned of real names: text and keys at any depth, every part of an `AgentResult`, job reports and results, and error messages. A handler can return real names and needs no cleaning of its own. If the function fails, the action doesn't run. The question in the confirm bar is for the user and keeps the real names.

A name is replaced only where no letter or digit touches it, so a sample called "A" leaves other words alone.

### Long jobs

A run that takes minutes (clustering, segmentation) is a `kind="compute"` action that
starts the module's own worker and returns at once. The Hub waits only about 90 s for
one call.

```python
@actions.action(kind="compute", group="clustering", sends=["summaries"])
def run_clustering(ctx, population: str):
    """Cluster a population in the background."""
    job = ctx.jobs.create(f"Clustering {population}")
    worker = service.start(population)          # the same worker the window's button uses
    worker.progress.connect(job.progress)       # job.progress(fraction, message), any thread
    worker.finished.connect(lambda r: job.finish(summarise(r)))
    worker.failed.connect(job.fail)
    job.on_cancel(worker.cancel)
    return job.started()                        # {"job_id": ..., "how_to_read": ...}
```

Declaring the first `compute` action adds `get_job` (progress, then the result, any
action result including pictures) and `cancel_job` (runs your `on_cancel` callbacks) to
the core group. If the user cancels in the window, call `job.cancel()` so the assistant
hears it. Finished jobs are kept for the last 20.

### Testing

`actions.run(name, arguments, policy=AgentPolicy(...), confirmer=lambda question: True)` runs an action exactly as a call from the Hub would, under any policy, with your own answer to "may it?".

## Rules

- **Handlers run on the module's GUI thread**, so they may use widgets directly. Keep them quick.
- **Changes go through the module's normal functions** (the ones its buttons call), so they appear on screen and in undo history. Give such an action `kind=CHANGE` (or `mutates=True`): it is refused when the user only allows reading.
- **Descriptions are for the assistant.** Say what the action returns, what the units are, and when to use it instead of another action.
- **Errors the assistant can fix** are an `AgentActionError` with a plain message. Any other exception is reported as a failure and logged.
- **Results:** a string, a JSON-serialisable value (numpy values are converted; sent as compact JSON), an `AgentImage`, or an `AgentResult` with several of these. `None` reads as "Done.". JSON over 200,000 characters is refused with a message to ask for less, never cut; plain text is cut with a note.
- **Inputs are checked** against the schema before the handler runs (type, required, enum, ranges, lengths, items). An argument the schema doesn't declare is refused, naming the closest one that exists; set `additionalProperties` in the schema to allow others.

## Wire protocol

The Hub sends two requests over the module's stdio control pipe:

| Request | Arguments | Answer |
|---|---|---|
| `agent_actions` | `{"policy"?: {...}}` or `{"all": true}` (every action, unfiltered: the Hub applies the policy itself) | `{"protocol": 2, "ready": bool, "actions": [{"name", "description", "input_schema", "group", "kind", "sends", "mutates", "title"?, "confirm"?}], "groups": [{"id", "title", "description", "default"}]}`, leaving out what the policy refuses |
| `agent_run` | `{"name": str, "arguments": dict, "policy"?: {...}}` | `{"content": [{"type": "text", "text"} \| {"type": "image", "data": base64, "mimeType"}], "isError": bool}` |

Without a `policy` (an older Hub), the defaults apply: full access, everything shared except event values, asking only for `confirm` actions. A protocol 1 Hub reads `mutates` and ignores the rest. A module on an older SDK answers both with `{"error": "Unknown method ..."}`, which the Hub reads as "no actions". `ready` is false while a module built with a factory is still creating its panel.

::: karcytics_sdk.plugin.agent

::: karcytics_sdk.plugin.agent_results

::: karcytics_sdk.plugin.agent_policy

::: karcytics_sdk.plugin.agent_confirm

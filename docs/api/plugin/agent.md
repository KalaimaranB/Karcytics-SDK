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

## Rules

- **Handlers run on the module's GUI thread**, so they may use widgets directly. Keep them quick.
- **Changes go through the module's normal functions** (the ones its buttons call), so they appear on screen and in undo history. Mark such an action `mutates=True`: the Hub hides it when the user only allows the assistant to read.
- **Descriptions are for the assistant.** Say what the action returns, what the units are, and when to use it instead of another action.
- **Errors the assistant can fix** are an `AgentActionError` with a plain message. Any other exception is reported as a failure and logged.
- **Results:** a string, a JSON-serialisable value (numpy values are converted), an `AgentImage`, or an `AgentResult` with several of these. `None` reads as "Done.".
- **Inputs are checked** against the schema before the handler runs (type, required, enum, ranges, lengths, items, `additionalProperties: false`).

## Wire protocol

The Hub sends two requests over the module's stdio control pipe:

| Request | Arguments | Answer |
|---|---|---|
| `agent_actions` | none | `{"protocol": 1, "ready": bool, "actions": [{"name", "description", "input_schema", "mutates", "title"?}]}` |
| `agent_run` | `{"name": str, "arguments": dict}` | `{"content": [{"type": "text", "text"} \| {"type": "image", "data": base64, "mimeType"}], "isError": bool}` |

A module on an older SDK answers both with `{"error": "Unknown method ..."}`, which the Hub reads as "no actions". `ready` is false while a module built with a factory is still creating its panel.

::: karcytics_sdk.plugin.agent

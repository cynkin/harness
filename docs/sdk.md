# The cuse SDK

`cuse.sdk` is cuse as a Python library. It is thin: `run` is `cuse.loop.run`, `device` is the
`cuse.mcp_device` tool set in your process. Every action still passes cuse's gate.

## Run a goal

```python
from cuse import sdk

outcome = sdk.run("list the .py files in this folder", workdir="C:/work", mode="ask")
print(outcome.status, outcome.answer)    # done | doubted | gave_up | out_of_budget | stopped | error
```

- `mode`: `plan`, `ask` (default), `edits` or `goal`.
- `toolsets`: e.g. `["files", "shell"]`; default is the configuration's.
- `on_event(event_dict)`: called for each event the run logs.
- `approve(question, facts) -> bool`: asked when the gate would ask the person. `facts` has
  `tool`, `args`, `kind`, `verdict`, `reason`. Default: every such question is refused. What the
  gate denies is never asked.

```python
def approve(question, facts):
    return facts["tool"] == "write_file" and facts["args"]["path"].endswith(".md")

sdk.run("write notes.md", mode="edits", on_event=print, approve=approve)
```

## Device tools in process

```python
with sdk.device(mode="ask", goal="open Notepad") as d:
    print(d.tools())                     # app_*, screen_*, look
    result = d.call("look", {})          # a ToolResult: .text, .ok
```

The same gate, session log and refusals as `python -m cuse.mcp_device`; with no `approve`
callback a question from the gate is refused.

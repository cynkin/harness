"""Draw the agent's control flow.

    python scripts/draw_graph.py

Writes runs/graph.mmd. Paste it into https://mermaid.live to see the diagram,
or read it as-is — it is short. This is the part loop.py cannot give you: the
routing rules are data, so they can be rendered instead of traced by hand.
"""
from agent import config
from legacy import graph

mermaid = graph.build().get_graph().draw_mermaid()
out = config.RUNS_DIR / "graph.mmd"
out.write_text(mermaid, encoding="utf-8")
print(mermaid)
print("saved", out)

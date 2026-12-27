"""cuse's settings as an MCP server over stdio (docs/designs/settings-mcp.md).

    python -m cuse.mcp_settings [--mode ask|edits|goal] [--goal "the person's request"] [--no-elicit]

The `settings` toolset (cuse/tools/settings.py) served the way cuse.mcp_device serves the device
tools: a session of its own and **cuse's gate on every call**. A change is the kind
`settings_change` (and `settings_from_content`); it asks in every mode but full auto (the owner,
8 Dec), and the client is asked by MCP elicitation. A client that cannot ask, or --no-elicit, gets
a refusal that says what the gate wanted to ask: never a yes. A server a run started is never
full auto (run-job.md): the gate checks that itself.
"""
from __future__ import annotations

import sys

from . import mcp_device


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a == "--toolsets" or a.startswith("--toolsets=") for a in argv):
        print("cuse.mcp_settings serves the settings toolset only", file=sys.stderr)
        return 2
    return mcp_device.main(argv + ["--toolsets", "settings"])


if __name__ == "__main__":
    sys.exit(main())

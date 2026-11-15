"""A before_tool hook for the bench: shell commands are not allowed (exit 2, the reason on stderr)."""
import json
import sys

call = json.load(sys.stdin)
sys.stderr.write(f"{call.get('tool')} is switched off by the person's settings for this task; "
                 "use the file tools instead.")
sys.exit(2)

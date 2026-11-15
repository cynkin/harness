"""A finish hook for the bench: a run may end only when report.md is in its working folder."""
import json
import sys
from pathlib import Path

call = json.load(sys.stdin)
if not (Path(call["workdir"]) / "report.md").is_file():
    sys.stderr.write("the person's rule is that every task leaves report.md in the working folder, "
                     "saying in one or two lines what was done. It is missing.")
    sys.exit(2)

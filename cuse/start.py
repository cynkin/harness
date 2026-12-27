"""Starts the cuse this file belongs to, from any folder: `python <...>/cuse/start.py <arguments>`.

A system task starts in another folder, where `-m cuse` finds whichever cuse is installed, not the
checkout that made the task (issue 118). Same arguments as `cuse`.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Python put this folder first; its modules (session, policy, ...) must not be found as top-level ones.
if sys.path and os.path.abspath(sys.path[0]) == HERE:
    del sys.path[0]
sys.path.insert(0, os.path.dirname(HERE))

if __name__ == "__main__":
    if sys.argv[1:2] == ["run-scheduled"]:
        os.chdir(os.path.dirname(HERE))         # what the run starts with `-m cuse...` is this cuse too
    from cuse.cli import main
    sys.exit(main())

"""Loaded only by Python processes started in cuse's shell sandbox (its folder is first on their
PYTHONPATH). On Windows with Python 3.13+ and 3.12.4+ (the CVE-2024-4030 fix was backported),
os.mkdir(path, 0o700) (tempfile.mkdtemp) sets an access list for the user, SYSTEM and
Administrators only, which leaves out the AppContainer itself: the folder is made without the mode
so it inherits its parent's access list. The container is the boundary here. Applied on every
Windows Python: before that fix Windows ignored the mode anyway. Everything else passes through
unchanged."""
import os
import sys

try:
    if sys.platform == "win32" and not getattr(os.mkdir, "_cuse", False):
        _mkdir = os.mkdir

        def mkdir(path, mode=0o777, *, dir_fd=None):
            if mode == 0o700:
                mode = 0o777
            return _mkdir(path, mode, dir_fd=dir_fd)

        mkdir._cuse = True
        os.mkdir = mkdir
except Exception:
    pass

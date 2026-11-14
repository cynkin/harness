---
name: notepad
description: Saving a file under a new name, or finding the settings, in Windows Notepad.
---

## When to use
The goal works in Notepad (notepad.exe) and needs Save As or a setting.

## Procedure
1. Save As is on the File menu (or ctrl+shift+s); the file name box is at the bottom of the dialog.
2. Settings is the gear at the top right of the window, not on a menu.

## Pitfalls
- A file saved by a shell command or write_file is simpler when the goal does not need Notepad itself.

## Verification
- The title bar shows the new file name; read_file on the path shows the text.
